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

from __future__ import annotations

import base64
import io
import time
from dataclasses import dataclass

import llm_client

# One application-owned budget per extraction job: the first try plus
# two transient retries. The SDK retry counter is turned off on this
# path so the two cannot stack. SUNSET: keep until image reuse (step C)
# owns recovery, then this stays as the only retry policy.
OCR_MAX_ATTEMPTS = 3
OCR_TIMEOUT_SECONDS = 120.0

COMPLETE_TEXT = 'complete_text'
COMPLETED_NO_TEXT = 'completed_no_text'
INCOMPLETE = 'incomplete'
FAILURE = 'failure'

_INCOMPLETE_STOPS = frozenset(('max_tokens', 'max_tokens_limit', 'length'))
_NON_RETRYABLE_NEEDLES = (
    'authentication', 'unauthorized', 'forbidden', 'permission denied',
    'invalid_api_key', 'invalid api key', 'incorrect api key',
    'invalid_request', 'invalid request', 'bad request',
    'credit balance', 'insufficient_quota', 'organization has been disabled',
)
_RETRYABLE_NEEDLES = (
    'rate limit', 'rate_limit', '429', 'overloaded', '529',
    'service unavailable', '503', '502', '504', 'internal server',
    'temporarily', 'timeout', 'timed out', 'connection reset',
    'connection aborted',
)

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


@dataclass
class OcrResult:
    """Typed picture-read outcome. Callers that still want the old
    None-or-text contract use `adapter_text`."""

    status: str
    text: str | None = None
    retryable: bool = False
    reason: str = ''
    attempts: int = 0
    stop_reason: str | None = None

    @property
    def adapter_text(self):
        if self.status == COMPLETE_TEXT and self.text:
            return self.text
        return None


def _ocr_sleep(seconds):
    """Backoff between owned OCR retries. Isolated so tests stub it."""
    if seconds and seconds > 0:
        time.sleep(seconds)


def classify_ocr_error(exc):
    """Return (retryable, reason) for a provider/SDK exception.

    Auth and invalid-request errors are never retried. Timeouts, rate
    limits, and overloaded/5xx answers may use the remaining job budget.
    """
    if exc is None:
        return False, 'unknown'
    if llm_client.is_timeout_error(exc):
        return True, 'timeout'
    msg = f'{type(exc).__name__}: {exc}'.lower()
    if 'rate limit' in msg or 'rate_limit' in msg or '429' in msg:
        return True, 'rate_limit'
    if any(needle in msg for needle in _NON_RETRYABLE_NEEDLES):
        return False, 'non_retryable'
    if any(needle in msg for needle in _RETRYABLE_NEEDLES):
        if 'timeout' in msg or 'timed out' in msg:
            return True, 'timeout'
        return True, 'transient'
    return False, 'non_retryable'


def classify_ocr_response(response):
    """Map a model reply to one of the four picture-read outcomes."""
    stop = getattr(response, 'stop_reason', None)
    try:
        text = (llm_client.response_text(response) or '').strip()
    except Exception:
        return OcrResult(INCOMPLETE, retryable=True, reason='unreadable_response',
                         stop_reason=stop)
    if stop in _INCOMPLETE_STOPS:
        return OcrResult(
            INCOMPLETE, text=text or None, retryable=True,
            reason='truncated', stop_reason=stop)
    if not text or text.upper() == 'NONE':
        return OcrResult(
            COMPLETED_NO_TEXT, retryable=False, reason='none',
            stop_reason=stop)
    return OcrResult(
        COMPLETE_TEXT, text=text, retryable=False, reason='ok',
        stop_reason=stop)


def _log_ocr_attempt(attempt, result=None, exc=None):
    if exc is not None:
        print(f"[sms-media] OCR attempt {attempt}/{OCR_MAX_ATTEMPTS} "
              f"failed ({type(exc).__name__}: {exc})")
        return
    result = result or OcrResult(FAILURE, reason='unknown', attempts=attempt)
    print(f"[sms-media] OCR attempt {attempt}/{OCR_MAX_ATTEMPTS} "
          f"status={result.status} reason={result.reason} "
          f"retryable={result.retryable} stop={result.stop_reason}")


def ocr_image_result(image_bytes: bytes, content_type: str,
                     client=None, prior_attempts=0, sleep=None) -> OcrResult:
    """Read one image and return a typed outcome.

    `prior_attempts` is the budget already spent on this same extraction
    job. A restart must not silently reset that count. A later new job
    starts at 0 and is the identifiable recovery.

    SDK retries are disabled on the client this function builds. Injected
    test clients are left alone.
    """
    prior_attempts = max(0, int(prior_attempts or 0))
    if prior_attempts >= OCR_MAX_ATTEMPTS:
        return OcrResult(
            FAILURE, retryable=False, reason='job_budget_spent',
            attempts=prior_attempts)
    if not image_bytes:
        return OcrResult(
            FAILURE, retryable=False, reason='empty_bytes',
            attempts=prior_attempts)
    ctype = (content_type or '').split(';')[0].strip().lower()
    if ctype not in SUPPORTED_IMAGE_TYPES:
        print(f"[sms-media] unsupported OCR content-type {ctype!r} — skipping")
        return OcrResult(
            FAILURE, retryable=False, reason='unsupported_type',
            attempts=prior_attempts)

    image_bytes, ctype = _shrink_for_ocr(image_bytes, ctype)
    try:
        b64 = base64.b64encode(image_bytes).decode('ascii')
    except Exception as e:                            # noqa: BLE001
        print(f"[sms-media] base64 encode failed: {type(e).__name__}")
        return OcrResult(
            FAILURE, retryable=False, reason='encode_failed',
            attempts=prior_attempts)

    model = _model()
    sleeper = _ocr_sleep if sleep is None else sleep
    if client is None:
        # VENDOR FAILOVER (2026-08-30). Was a direct anthropic.Anthropic()
        # — the picture-to-words path missed when the org went dark. The
        # same-day failover moved the scanner and the parser and skipped
        # this one, so every texted photo failed silently and a photo with
        # a caption fell through to the caption alone.
        # max_retries=0 is paired with the owned budget below. Do not
        # change retries on other make_client callers.
        client = llm_client.make_client(
            timeout=OCR_TIMEOUT_SECONDS, max_retries=0)

    last = None
    remaining = OCR_MAX_ATTEMPTS - prior_attempts
    for i in range(remaining):
        attempt = prior_attempts + i + 1
        try:
            response = client.messages.create(
                model=model,
                max_tokens=MAX_OCR_TOKENS,
                messages=[{
                    "role": "user",
                    "content": [
                        {"type": "image",
                         "source": {"type": "base64", "media_type": ctype,
                                    "data": b64}},
                        {"type": "text", "text": _OCR_PROMPT},
                    ],
                }],
            )
        except Exception as e:                            # noqa: BLE001
            retryable, reason = classify_ocr_error(e)
            _log_ocr_attempt(attempt, exc=e)
            last = OcrResult(
                FAILURE, retryable=retryable, reason=reason, attempts=attempt)
            if retryable and attempt < OCR_MAX_ATTEMPTS:
                sleeper(0.5 * (i + 1))
                continue
            return last

        try:
            from claude_usage import log as _log_claude
            _log_claude(response, caller='sms_ocr', model=model)
        except Exception:
            pass

        result = classify_ocr_response(response)
        result.attempts = attempt
        _log_ocr_attempt(attempt, result=result)
        if result.status in (COMPLETE_TEXT, COMPLETED_NO_TEXT):
            return result
        last = result
        if result.retryable and attempt < OCR_MAX_ATTEMPTS:
            sleeper(0.5 * (i + 1))
            continue
        return result
    return last or OcrResult(
        FAILURE, retryable=False, reason='job_budget_spent',
        attempts=prior_attempts)


def ocr_image(image_bytes: bytes, content_type: str,
              client=None) -> str:
    """Extract text from an image via Claude's image content block.

    Returns the transcribed text, or None when there's nothing usable (empty
    bytes, unsupported type, the model says NONE, or any error). Never raises —
    the caller treats None as "OCR was thin" and falls back to the confirm ask.

    `client` is an injectable seam so tests drive the extraction without a live
    Anthropic call. This is the compatibility adapter: typed outcomes live on
    `ocr_image_result`.
    """
    return ocr_image_result(image_bytes, content_type, client=client).adapter_text
