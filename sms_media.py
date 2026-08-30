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

import llm_client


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


def _model():
    """Resolve the digest model from config the same way the rest of the
    pipeline does; fall back to the pinned default if config is unreadable."""
    try:
        from main import load_config
        return (load_config().get('claude', {}).get('model')
                or 'claude-sonnet-4-6')
    except Exception:
        return 'claude-sonnet-4-6'


def ocr_image(image_bytes: bytes, content_type: str,
              client=None) -> str:
    """Extract text from an image via Claude's image content block.

    Returns the transcribed text, or None when there's nothing usable (empty
    bytes, unsupported type, the model says NONE, or any error). Never raises —
    the caller treats None as "OCR was thin" and falls back to the confirm ask.

    `client` is an injectable seam so tests drive the extraction without a live
    Anthropic call.
    """
    if not image_bytes:
        return None
    ctype = (content_type or '').split(';')[0].strip().lower()
    if ctype not in SUPPORTED_IMAGE_TYPES:
        print(f"[sms-media] unsupported OCR content-type {ctype!r} — skipping")
        return None

    try:
        b64 = base64.b64encode(image_bytes).decode('ascii')
    except Exception as e:                            # noqa: BLE001
        print(f"[sms-media] base64 encode failed: {type(e).__name__}")
        return None

    model = _model()
    try:
        # VENDOR FAILOVER (2026-08-30). Was `anthropic.Anthropic(timeout=120.0)`.
        # The same-day failover moved the scanner and the parser onto
        # llm_client and MISSED this call, which is the one that turns a
        # texted photo into text at all. With the Anthropic organisation
        # disabled every OCR raised, returned None, and a photo-with-caption
        # fell through to the caption alone -- so the founder's screenshot of
        # a survey deadline came back "Hmm, I couldn't find a date or to-do in
        # that one. Try a photo of the flyer itself" while she was looking at
        # the photo she had just sent (2026-08-30).
        #
        # OFF (ONESHOT_XAI_ENABLED unset) = stock anthropic.Anthropic(
        # timeout=120.0) and resolve_model is the identity, so this is
        # byte-identical. ON = the vendor the rest of the live path already
        # uses. An injected test client still wins.
        client = client or llm_client.make_client(timeout=120.0)
        model = llm_client.resolve_model(model)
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
        # The MESSAGE, not just the class. `AuthenticationError` alone reads
        # like a transient blip; "organization has been disabled" is the
        # sentence that would have named this outage on day one.
        print(f"[sms-media] OCR call failed (returning None): "
              f"{type(e).__name__}: {e}")
        return None

    try:
        from claude_usage import log as _log_claude
        _log_claude(response, caller='sms_ocr', model=model)
    except Exception:
        pass

    try:
        # Grok (and Sonnet 5) may lead with a thinking block; the shared
        # helper skips it. One implementation, in llm_client (2026-08-30).
        text = llm_client.response_text(response).strip()
    except Exception:
        return None

    if not text or text.strip().upper() == 'NONE':
        return None
    return text
