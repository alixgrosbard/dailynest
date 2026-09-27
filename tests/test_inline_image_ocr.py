"""September audit — inline-image flyer OCR pair.

The B-30 OCR path collected only filename-gated ATTACHMENT image parts; inline
<img> body flyers (a Meet-the-Teacher flyer whose date lives only inside the
image) were never OCR'd. AND the whole tesseract path is a silent no-op in prod
(Render's pip-only Python runtime has no tesseract binary — confirmed in
docs/CODE_QUALITY_AUDIT_2026-05-29.md and render.yaml).

Fix:
  - OCR now routes through sms_media.ocr_image (Claude vision), the engine
    proven to work on Render; tesseract stays as a local fast path only.
  - Inline body images are collected (image/jpeg|png, no filename), size-gated
    (>= 30KB and <= 5MB), capped at 2 per email, behind a default-OFF flag
    GMAIL_INLINE_IMAGE_OCR_ENABLED.
  - Every per-part failure is logged and skipped so one bad part can't swallow
    the rest.

conftest mocks the gmail_client module (Google deps aren't import-safe in CI),
so we load the REAL module by file path and skip if its deps are unavailable.
"""
import base64
import importlib.util
import os
import sys
from unittest.mock import MagicMock, patch

import pytest

_REAL = None


def _fake_sms(text=None, side_effect=None):
    """A stand-in `sms_media` whose typed reader returns real OcrOutcomes.

    `text` becomes a complete `text` outcome (None → `no_text`); a
    `side_effect` list may mix exceptions and strings, in call order.
    """
    import sms_media as real
    fake = MagicMock()
    for name in ('OcrOutcome', 'STATUS_TEXT', 'STATUS_NO_TEXT',
                 'STATUS_UNCERTAIN', 'STATUS_FAILED', 'STATUS_SKIPPED',
                 'MAX_ATTEMPTS', 'SUPPORTED_IMAGE_TYPES'):
        setattr(fake, name, getattr(real, name))

    def _outcome(value):
        if isinstance(value, BaseException):
            raise value
        if value:
            return real.OcrOutcome(real.STATUS_TEXT, text=str(value).strip(),
                                   attempts=1)
        return real.OcrOutcome(real.STATUS_NO_TEXT, attempts=1)

    if side_effect is not None:
        queue = (list(side_effect) if isinstance(side_effect, (list, tuple))
                 else [side_effect])
        fake.ocr_image_outcome.side_effect = lambda *a, **k: _outcome(queue.pop(0))
    else:
        fake.ocr_image_outcome.side_effect = lambda *a, **k: _outcome(text)
    return fake


def _real_gmail_client():
    global _REAL
    if _REAL is None:
        path = os.path.join(os.path.dirname(__file__), '..', 'gmail_client.py')
        spec = importlib.util.spec_from_file_location('gmail_client_real_ocr', path)
        mod = importlib.util.module_from_spec(spec)
        try:
            spec.loader.exec_module(mod)
        except Exception as e:  # deps unavailable in this env
            pytest.skip(f"real gmail_client not importable here: {type(e).__name__}: {e}")
        _REAL = mod
    return _REAL


def _client():
    return _real_gmail_client().GmailClient.__new__(_real_gmail_client().GmailClient)


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode('ascii')


def _inline_img_part(mime, size, with_data=True, filename=None):
    body = {'size': size}
    if with_data:
        body['data'] = _b64(b'x' * max(size, 1))
    part = {'mimeType': mime, 'body': body}
    if filename:
        part['filename'] = filename
    return part


# --- flag gating ------------------------------------------------------------

def test_inline_ocr_flag_default_off(monkeypatch):
    monkeypatch.delenv('GMAIL_INLINE_IMAGE_OCR_ENABLED', raising=False)
    assert _real_gmail_client().GmailClient._inline_image_ocr_enabled() is False


def test_inline_ocr_flag_on(monkeypatch):
    monkeypatch.setenv('GMAIL_INLINE_IMAGE_OCR_ENABLED', '1')
    assert _real_gmail_client().GmailClient._inline_image_ocr_enabled() is True
    monkeypatch.setenv('GMAIL_INLINE_IMAGE_OCR_ENABLED', 'off')
    assert _real_gmail_client().GmailClient._inline_image_ocr_enabled() is False


# --- inline part collection -------------------------------------------------

def test_collects_inline_png_and_jpeg_without_filename():
    c = _client()
    payload = {'parts': [
        _inline_img_part('image/png', 40000),
        _inline_img_part('image/jpeg', 60000),
    ]}
    out = []
    c._collect_inline_image_parts(payload, out)
    assert len(out) == 2


def test_skips_filename_attachments_and_non_png_jpeg():
    c = _client()
    payload = {'parts': [
        _inline_img_part('image/png', 40000, filename='flyer.png'),  # attachment, not inline
        _inline_img_part('image/gif', 40000),                        # gif not OCR'd
        _inline_img_part('text/html', 40000, with_data=True),        # not an image
    ]}
    out = []
    c._collect_inline_image_parts(payload, out)
    assert out == []


def test_skips_inline_part_with_no_bytes():
    c = _client()
    payload = {'parts': [{'mimeType': 'image/png', 'body': {'size': 40000}}]}
    out = []
    c._collect_inline_image_parts(payload, out)
    assert out == []


# --- OCR engine routing (vision) --------------------------------------------

def test_ocr_routes_through_vision_only_when_allowed():
    """Vision is OPT-IN (hub gate 2026-07-19): without allow_vision=True the
    call yields '' when tesseract is absent — byte-identical to today's prod.
    With allow_vision=True, bytes go to sms_media.ocr_image."""
    c = _client()
    fake_sms = _fake_sms('  Back-to-School Night Sept 9  ')
    with patch.dict(sys.modules, {'sms_media': fake_sms}), \
            patch.dict(sys.modules, {'pytesseract': None}):
        # Default (no opt-in): today's prod behavior exactly.
        assert c._ocr_image_bytes(b'\x89PNG-bytes', 'image/png') == ''
        fake_sms.ocr_image_outcome.assert_not_called()
        # Opt-in: vision runs.
        text = c._ocr_image_bytes(b'\x89PNG-bytes', 'image/png',
                                  allow_vision=True)
    assert text == 'Back-to-School Night Sept 9'
    fake_sms.ocr_image_outcome.assert_called_once()


def test_ocr_fail_open_on_vision_error():
    c = _client()
    fake_sms = _fake_sms(side_effect=RuntimeError('boom'))
    with patch.dict(sys.modules, {'sms_media': fake_sms}), \
            patch.dict(sys.modules, {'pytesseract': None}):
        assert c._ocr_image_bytes(b'bytes', 'image/png',
                                  allow_vision=True) == ''


def test_ocr_empty_bytes_returns_empty():
    assert _client()._ocr_image_bytes(b'', 'image/png') == ''


# --- end-to-end through _extract_image_attachments --------------------------

def test_tracking_pixel_not_ocrd(monkeypatch):
    """A tiny (< 30KB) inline image — a tracking pixel or logo — must NOT be
    OCR'd even with the flag on."""
    monkeypatch.setenv('GMAIL_INLINE_IMAGE_OCR_ENABLED', '1')
    c = _client()
    fake_sms = _fake_sms('should not be called')
    payload = {'parts': [_inline_img_part('image/png', 800)]}  # 800 bytes
    with patch.dict(sys.modules, {'sms_media': fake_sms}), \
            patch.dict(sys.modules, {'pytesseract': None}):
        out = c._extract_image_attachments(payload, 'mid')
    assert out == ''
    fake_sms.ocr_image_outcome.assert_not_called()


def test_inline_flyer_ocrd_when_flag_on(monkeypatch):
    monkeypatch.setenv('GMAIL_INLINE_IMAGE_OCR_ENABLED', '1')
    c = _client()
    fake_sms = _fake_sms('Meet the Teacher — Sept 12, 6pm, Room 204')
    payload = {'parts': [_inline_img_part('image/png', 45000)]}
    with patch.dict(sys.modules, {'sms_media': fake_sms}), \
            patch.dict(sys.modules, {'pytesseract': None}):
        out = c._extract_image_attachments(payload, 'mid')
    assert 'Meet the Teacher' in out
    assert '[inline image]' in out


def test_inline_flyer_ignored_when_flag_off(monkeypatch):
    monkeypatch.delenv('GMAIL_INLINE_IMAGE_OCR_ENABLED', raising=False)
    c = _client()
    fake_sms = _fake_sms('should not run')
    payload = {'parts': [_inline_img_part('image/png', 45000)]}
    with patch.dict(sys.modules, {'sms_media': fake_sms}), \
            patch.dict(sys.modules, {'pytesseract': None}):
        out = c._extract_image_attachments(payload, 'mid')
    assert out == ''
    fake_sms.ocr_image_outcome.assert_not_called()


def test_one_bad_part_does_not_swallow_the_rest(monkeypatch):
    """A part that raises during OCR must be logged and skipped; the next good
    part still contributes."""
    monkeypatch.setenv('GMAIL_INLINE_IMAGE_OCR_ENABLED', '1')
    c = _client()
    fake_sms = _fake_sms(side_effect=[RuntimeError('bad part'), 'Good flyer text'])
    payload = {'parts': [
        _inline_img_part('image/png', 45000),
        _inline_img_part('image/jpeg', 45000),
    ]}
    with patch.dict(sys.modules, {'sms_media': fake_sms}), \
            patch.dict(sys.modules, {'pytesseract': None}):
        out = c._extract_image_attachments(payload, 'mid')
    # First raised (fail-open -> ''), second succeeded.
    assert 'Good flyer text' in out


def test_inline_cap_two_per_email(monkeypatch):
    monkeypatch.setenv('GMAIL_INLINE_IMAGE_OCR_ENABLED', '1')
    c = _client()
    fake_sms = _fake_sms('text')
    payload = {'parts': [_inline_img_part('image/png', 45000) for _ in range(5)]}
    with patch.dict(sys.modules, {'sms_media': fake_sms}), \
            patch.dict(sys.modules, {'pytesseract': None}):
        c._extract_image_attachments(payload, 'mid')
    # Capped at 2 vision calls despite 5 qualifying inline images.
    assert fake_sms.ocr_image_outcome.call_count == 2


# --- attachment path: its own switch, ON by default -------------------------
# The attachment OCR path has always been on, but tesseract is absent in prod so
# it silently returned ''. Vision is the only engine that answers there.
#
# Until 2026-08-31 the vision fallback for an ATTACHED image was gated on
# GMAIL_INLINE_IMAGE_OCR_ENABLED, the inline-body-image flag, which is off by
# default — so an attached photo of a schedule read as nothing. That is the same
# miss class as a calendar exported as a picture PDF, and the founder's call on
# it was explicit: "it must read dates even if the PDF is a picture with no real
# text. its critical we pull dates out."
#
# So an attached image now reads by default, on PDF_PICTURE_OCR_ENABLED (unset =
# ON, a brake not a gate). INLINE body images keep the old opt-in flag: those are
# logos and banners on nearly every marketing email, which is the high-volume,
# low-value spend that flag was created to hold back.

def _attachment_img_part(mime, size):
    return _inline_img_part(mime, size, with_data=True, filename='flyer.png')


def test_attachment_ocr_reads_by_default(monkeypatch):
    """An attached picture of a schedule is often the only copy of those dates
    a parent has, so it reaches the vision engine with no flag set."""
    monkeypatch.delenv('GMAIL_INLINE_IMAGE_OCR_ENABLED', raising=False)
    monkeypatch.delenv('PDF_PICTURE_OCR_ENABLED', raising=False)
    c = _client()
    fake_sms = _fake_sms('Cross Country meet: Sept 8')
    payload = {'parts': [_attachment_img_part('image/png', 60000)]}
    with patch.dict(sys.modules, {'sms_media': fake_sms}), \
            patch.dict(sys.modules, {'pytesseract': None}):
        out = c._extract_image_attachments(payload, 'mid')
    assert 'Sept 8' in out
    assert '[flyer.png]' in out
    fake_sms.ocr_image_outcome.assert_called_once()


def test_attachment_ocr_stops_when_the_brake_is_pulled(monkeypatch):
    """The brake exists for cost. Pulling it restores the old silence."""
    monkeypatch.delenv('GMAIL_INLINE_IMAGE_OCR_ENABLED', raising=False)
    monkeypatch.setenv('PDF_PICTURE_OCR_ENABLED', '0')
    c = _client()
    fake_sms = _fake_sms('should not run')
    payload = {'parts': [_attachment_img_part('image/png', 60000)]}
    with patch.dict(sys.modules, {'sms_media': fake_sms}), \
            patch.dict(sys.modules, {'pytesseract': None}):
        out = c._extract_image_attachments(payload, 'mid')
    assert out == ''
    fake_sms.ocr_image_outcome.assert_not_called()


def test_attachment_ocr_does_not_need_the_inline_flag(monkeypatch):
    """The inline flag no longer speaks for the attachment path."""
    monkeypatch.setenv('GMAIL_INLINE_IMAGE_OCR_ENABLED', '1')
    c = _client()
    fake_sms = _fake_sms('Supply list: glue sticks, folder, Sept 8')
    payload = {'parts': [_attachment_img_part('image/png', 60000)]}
    with patch.dict(sys.modules, {'sms_media': fake_sms}), \
            patch.dict(sys.modules, {'pytesseract': None}):
        out = c._extract_image_attachments(payload, 'mid')
    assert 'Supply list' in out
    assert '[flyer.png]' in out
    fake_sms.ocr_image_outcome.assert_called_once()
