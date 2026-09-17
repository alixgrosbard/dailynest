"""Dates that live in an attachment must reach the writer.

Three holes, all measured on main on 2026-08-31, all in the path between
"gmail_client read the PDF" and "the model saw the dates":

  1. The 2.0 letter capped every body at 2500 characters. A school email is
     portal boilerplate at the top and the Year at a Glance below it, so the
     cap kept the boilerplate and dropped the calendar. Danielle Aaron's
     Packer "26-27 calendar" letter shipped with nothing in it (Resend
     86ebc649, Sunday 2026-08-30 7:13am ET).

  2. BOTH engines quote-stripped the body before looking for the attachment.
     gmail_client appends extracted attachment text to the END of the body, so
     any reply-attribution marker above it deleted the whole block — and a
     marker inside the extracted PDF text cut the dates that followed. Measured
     on main: a reply-shaped body with a calendar PDF came out of 2.0's
     trim_body at 65 characters with zero dates, and 1.0's _compact_body did
     the same. 1.0's 30k attachment cap never even engaged, because the marker
     it keys on had already been deleted.

  3. A calendar exported as a picture has no text layer, so every page
     extracted to nothing and the attachment was reported empty. Founder,
     2026-08-31: "it must read dates even if the PDF is a picture with no real
     text. its critical we pull dates out."
"""

import base64
import importlib.util
import io
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import attachment_text  # noqa: E402
import oneshot_digest as od  # noqa: E402
from attachment_text import (  # noqa: E402
    DOCX_MARKER, ICS_MARKER, IMAGE_MARKER, PDF_MARKER, XLSX_MARKER,
)

_GMAIL_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'gmail_client.py')
_REAL_GMAIL = None


def _real_gmail_client():
    """conftest installs a MagicMock for `gmail_client`, so load the real file
    by path — the same trick test_pdf_extraction_resilience.py uses."""
    global _REAL_GMAIL
    if _REAL_GMAIL is None:
        spec = importlib.util.spec_from_file_location(
            'gmail_client_real_attach_test', _GMAIL_PATH)
        mod = importlib.util.module_from_spec(spec)
        try:
            spec.loader.exec_module(mod)
        except Exception as e:
            pytest.skip(f'real gmail_client not importable: {type(e).__name__}: {e}')
        _REAL_GMAIL = mod
    return _REAL_GMAIL

DATES = ('September 8', 'September 9', 'September 17')

YEAR_AT_A_GLANCE = (
    "YEAR AT A GLANCE 2026-2027\n"
    "New Family Orientation: Tuesday, September 8, 2026\n"
    "First Day of School: Wednesday, September 9, 2026\n"
    "Back to School Night: Thursday, September 17, 2026\n"
)

# The shape that shipped empty: enough portal prose to blow past 2500 chars,
# with the calendar underneath.
BOILERPLATE = "Log in to the parent portal with your email address. " * 120


def _packer_body(prose):
    return prose + '\n\n' + PDF_MARKER + '\n\n' + YEAR_AT_A_GLANCE


def _dates_in(text):
    return [d for d in DATES if d in text]


# ---------------------------------------------------------------------------
# The shared split
# ---------------------------------------------------------------------------

def test_every_marker_gmail_client_writes_is_recognized():
    """gmail_client and the readers import the same constants, so a marker
    cannot be added in one place and missed in the other."""
    with open(_GMAIL_PATH) as fh:
        src = fh.read()
    for marker in attachment_text.MARKERS:
        assert attachment_text.has_attachment_text('x\n' + marker + '\ny')
    # The writer must not carry its own literal copies any more.
    for literal in ('--- PDF ATTACHMENT TEXT ---', '--- DOCX ATTACHMENT ---',
                    '--- XLSX ATTACHMENT ---', '--- IMAGE ATTACHMENT (OCR) ---'):
        assert f"'{literal}'" not in src, (
            f'gmail_client still hardcodes {literal}; import it from '
            'attachment_text so writer and readers cannot drift')


def test_ics_and_ocr_markers_now_count_as_attachment_text():
    """The 1.0 predicate used to know only PDF/DOCX/XLSX. An .ics invite and
    an OCR'd image are date-dense and were getting the low cap."""
    from claude_parser import _has_attachment_text
    for marker in (ICS_MARKER, IMAGE_MARKER):
        assert _has_attachment_text('body\n' + marker + '\ndates')
    # ...without losing the three it already knew.
    for marker in (PDF_MARKER, DOCX_MARKER, XLSX_MARKER):
        assert _has_attachment_text('body\n' + marker + '\ndates')
    assert not _has_attachment_text('an ordinary email with no attachment')
    assert not _has_attachment_text('')
    assert not _has_attachment_text(None)


def test_split_takes_the_earliest_marker():
    """An email with a PDF and an .ics is one block from the first marker
    down, so no attachment can be stranded above the split."""
    body = ('prose\n\n' + PDF_MARKER + '\ncalendar\n\n'
            + ICS_MARKER + '\ninvite')
    prose, attachment = attachment_text.split_attachment(body)
    assert prose.strip() == 'prose'
    assert PDF_MARKER in attachment and ICS_MARKER in attachment
    assert 'calendar' in attachment and 'invite' in attachment


def test_split_is_lossless_and_inert_without_a_marker():
    body = 'just an email'
    prose, attachment = attachment_text.split_attachment(body)
    assert (prose, attachment) == (body, '')
    for raw in (None, ''):
        assert attachment_text.split_attachment(raw) == ('', '')


def test_protecting_attachment_never_runs_the_transform_on_the_block():
    seen = []

    def transform(text):
        seen.append(text)
        return 'REWRITTEN'

    out = attachment_text.protecting_attachment(_packer_body('hello'), transform)
    assert seen == ['hello\n\n'], 'transform saw the attachment block'
    assert out.startswith('REWRITTEN')
    assert _dates_in(out) == list(DATES)


def test_protecting_attachment_keeps_the_block_when_prose_is_all_quoted():
    """A body that is entirely quoted reply collapses to the attachment. The
    dates in a calendar the school attached are real whoever replied to whom."""
    out = attachment_text.protecting_attachment(
        _packer_body('quoted'), lambda _t: '')
    assert _dates_in(out) == list(DATES)
    assert out.startswith(PDF_MARKER)


def test_protecting_attachment_fails_open_to_the_old_behaviour():
    def boom(_text):
        raise RuntimeError('nope')

    with pytest.raises(RuntimeError):
        attachment_text.protecting_attachment(_packer_body('hi'), boom)


# ---------------------------------------------------------------------------
# Hole 1 — the 2500-character cut (2.0)
# ---------------------------------------------------------------------------

def test_2500_cut_no_longer_eats_the_calendar():
    body = _packer_body(BOILERPLATE)
    assert len(BOILERPLATE) > od.MAX_BODY_CHARS, 'fixture must exceed the cap'
    out = od.trim_body(body)
    assert _dates_in(out) == list(DATES), (
        'the Packer shape: boilerplate over the cap, calendar below it')
    assert PDF_MARKER in out


def test_default_writer_view_keeps_the_complete_cleaned_prose():
    out = od.trim_body(_packer_body(BOILERPLATE))
    prose, _attachment = attachment_text.split_attachment(out)
    assert prose.strip() == BOILERPLATE.strip()
    assert '[truncated]' not in prose


def test_default_writer_view_keeps_the_complete_cleaned_attachment():
    huge = 'March 3 event. ' * 8000
    out = od.trim_body(_packer_body('short prose') .replace(
        YEAR_AT_A_GLANCE, huge))
    _prose, attachment = attachment_text.split_attachment(out)
    assert huge.strip() in attachment
    assert '[truncated]' not in attachment


def test_default_writer_view_keeps_a_complete_plain_body():
    plain = 'Hello families. ' * 400
    out = od.trim_body(plain)
    assert out == plain.strip()
    short = 'one line'
    assert od.trim_body(short) == short


def test_explicit_recovery_cap_still_bounds_prose_and_attachment():
    huge = 'March 3 event. ' * 8000
    out = od.trim_body(
        _packer_body(BOILERPLATE).replace(YEAR_AT_A_GLANCE, huge),
        max_chars=od.MAX_BODY_CHARS, attach_chars=od.ATTACHMENT_BODY_CHARS)
    prose, attachment = attachment_text.split_attachment(out)
    assert len(prose) <= od.MAX_BODY_CHARS + 32
    assert len(attachment) <= od.ATTACHMENT_BODY_CHARS + 64
    assert '[truncated]' in prose and '[truncated]' in attachment


# ---------------------------------------------------------------------------
# Hole 2 — the quoted-reply strip deleting the block
# ---------------------------------------------------------------------------

REPLY_PROSE = (
    "Please see the attached Year at a Glance.\n\n"
    "On Fri, Aug 22, 2026 at 9:02 AM Packer Communications "
    "<comms@packer.edu> wrote:\n"
    "> Reminder to log in to the parent portal.\n" + BOILERPLATE
)

# The nastier one: the marker is INSIDE the text pypdf pulled out of the PDF.
PDF_WITH_INNER_MARKER = (
    'Hi families, see attached.\n\n' + PDF_MARKER + '\n\n'
    'YEAR AT A GLANCE 2026-2027\n'
    'On Mon, Jun 2, 2026 at 8:00 AM Head of School wrote:\n'
    'New Family Orientation: Tuesday, September 8, 2026\n'
    'First Day of School: Wednesday, September 9, 2026\n'
    'Back to School Night: Thursday, September 17, 2026\n'
)


@pytest.mark.parametrize('label,body', [
    ('reply marker in the email prose', _packer_body(REPLY_PROSE)),
    ('reply marker inside the PDF text', PDF_WITH_INNER_MARKER),
])
def test_2_0_keeps_the_dates_through_a_reply_marker(label, body):
    out = od.trim_body(body)
    assert _dates_in(out) == list(DATES), label


@pytest.mark.parametrize('label,body', [
    ('reply marker in the email prose', _packer_body(REPLY_PROSE)),
    ('reply marker inside the PDF text', PDF_WITH_INNER_MARKER),
])
def test_1_0_keeps_the_dates_through_a_reply_marker(label, body):
    from claude_parser import ClaudeParser, _has_attachment_text
    out = ClaudeParser._compact_body(body)
    assert _dates_in(out) == list(DATES), label
    assert _has_attachment_text(out), (
        'the marker must survive, or the 30k attachment cap never engages')


def test_1_0_still_strips_a_quoted_newsletter_when_there_is_no_attachment():
    """The 2026-06-02 anti-phantom behaviour is untouched: a reply that quotes
    a school newsletter still loses the quoted block."""
    from claude_parser import ClaudeParser
    body = ('Thanks!\n\n'
            'On Mon, Jun 2, 2026 at 8:00 AM Dalton wrote:\n'
            '> Field Day is Tuesday, September 8, 2026\n')
    out = ClaudeParser._compact_body(body)
    assert 'September 8' not in out


def test_lean_retry_keeps_the_calendar_too():
    """A provider timeout shrinks the window. It must not cost a first day.

    The retry has to stay small or it times out again, so the budget does not
    grow — it is spent on the calendar instead of the login prose above it."""
    body = _packer_body(BOILERPLATE)
    lean = od._lean_emails([{'body': body, 'subject': '26-27 calendar'}])
    assert _dates_in(lean[0]['body']) == list(DATES)
    assert len(lean[0]['body']) <= od.LEAN_BODY_CHARS
    # A body with no attachment is sliced exactly as before.
    plain = 'x' * 5000
    assert od._lean_emails([{'body': plain}])[0]['body'] == plain[:od.LEAN_BODY_CHARS]


def test_lean_retry_finds_an_ocred_image_too():
    """The marker list main carried named four of gmail_client's five markers,
    so an OCR'd photo of a schedule was invisible to every reader that keys on
    it. Sharing one list is what closes that, and this is the seam it mattered
    at most: the shrunk retry drops everything above the marker."""
    body = BOILERPLATE + '\n\n' + IMAGE_MARKER + '\n\n' + YEAR_AT_A_GLANCE
    lean = od._lean_emails([{'body': body}])
    assert _dates_in(lean[0]['body']) == list(DATES)


# ---------------------------------------------------------------------------
# Hole 3 — a calendar that is a picture
# ---------------------------------------------------------------------------

def _picture_pdf_bytes():
    """A real image-only PDF: text drawn into a bitmap, saved as PDF. No text
    layer, one embedded raster per page — exactly what a school office's
    'export the calendar' produces."""
    from PIL import Image, ImageDraw
    img = Image.new('RGB', (1700, 2200), 'white')
    d = ImageDraw.Draw(img)
    y = 120
    for line in YEAR_AT_A_GLANCE.splitlines():
        d.text((100, y), line, fill='black')
        y += 90
    buf = io.BytesIO()
    img.save(buf, format='PDF', resolution=150.0)
    return buf.getvalue()


def _reader(pdf_bytes):
    from pypdf import PdfReader
    return PdfReader(io.BytesIO(pdf_bytes))


def _client():
    cls = _real_gmail_client().GmailClient
    c = cls.__new__(cls)
    c._pdf_fetch_sleep = lambda *a, **k: None
    return c


def _b64(raw):
    return base64.urlsafe_b64encode(raw).decode('ascii')


def test_a_picture_pdf_really_has_no_text_layer():
    """Guards the premise: if this ever extracts text, the fixture is wrong
    and the OCR tests below would pass for the wrong reason."""
    reader = _reader(_picture_pdf_bytes())
    assert all(not (p.extract_text() or '').strip() for p in reader.pages)


def test_picture_pdf_pages_are_handed_to_ocr_as_a_supported_image():
    """The whole point: pypdf gives us the page raster with no rasterizer and
    no system binary, because Render has neither poppler nor tesseract."""
    import sms_media
    seen = []
    client = _client()
    client._ocr_image_bytes = lambda raw, ctype, allow_vision=False, **_kw: (
        seen.append((len(raw), ctype, allow_vision)) or YEAR_AT_A_GLANCE)

    out = client._ocr_pdf_page_images(_reader(_picture_pdf_bytes()), 'cal.pdf')

    assert _dates_in(out) == list(DATES)
    assert len(seen) == 1, 'one page, one vision call'
    size, ctype, allow_vision = seen[0]
    assert size > 0
    assert ctype in sms_media.SUPPORTED_IMAGE_TYPES, (
        f'{ctype} would be refused by the OCR engine')
    assert allow_vision is True, (
        'tesseract is absent on Render; vision is the only engine that answers')


def test_picture_pdf_dates_reach_the_extracted_text_and_the_writer():
    """End to end through the real extractor, then through 2.0's trim."""
    client = _client()
    client._ocr_image_bytes = lambda *_a, **_k: YEAR_AT_A_GLANCE
    client._collect_pdf_parts = lambda payload, out: out.append(
        {'filename': 'YearAtAGlance.pdf',
         'body': {'attachmentId': 'att-1'}})
    client._fetch_attachment_data = lambda _mid, _aid: _b64(_picture_pdf_bytes())

    status = client._extract_pdf_text_with_status({}, 'msg-1')

    assert status['ocred'] == 1
    assert status['empty'] == 0, 'a picture we CAN read is not empty'
    assert status['empty_filenames'] == []
    assert _dates_in(status['text']) == list(DATES)
    assert 'YearAtAGlance.pdf' in status['text']

    body = 'Please see attached.\n\n' + PDF_MARKER + '\n\n' + status['text']
    assert _dates_in(od.trim_body(body)) == list(DATES)


def test_a_picture_we_cannot_read_still_reports_empty_for_the_pointer():
    """When OCR comes back thin, 1.0's 'open the attached <filename>' pointer
    must still fire — it is the honest fallback, and it keys on empty."""
    client = _client()
    client._ocr_image_bytes = lambda *_a, **_k: ''
    client._collect_pdf_parts = lambda payload, out: out.append(
        {'filename': 'Sept_Calendar.pdf', 'body': {'attachmentId': 'a'}})
    client._fetch_attachment_data = lambda _m, _a: _b64(_picture_pdf_bytes())

    status = client._extract_pdf_text_with_status({}, 'm')

    assert status['ocred'] == 0
    assert status['empty'] == 1
    assert status['empty_filenames'] == ['Sept_Calendar.pdf']
    assert status['text'] == ''


def test_a_text_pdf_never_calls_ocr(monkeypatch):
    """No new spend on the PDFs we could already read."""
    client = _client()
    called = []
    client._ocr_pdf_page_images = lambda *a, **k: called.append(1) or ''
    client._collect_pdf_parts = lambda payload, out: out.append(
        {'filename': 'text.pdf', 'body': {'attachmentId': 'a'}})
    client._fetch_attachment_data = lambda _m, _a: _b64(_picture_pdf_bytes())

    # Same fixture, but the pages now report a text layer — the one seam that
    # decides whether OCR is reached.
    reader = _reader(_picture_pdf_bytes())
    for page in reader.pages:
        page.extract_text = lambda: YEAR_AT_A_GLANCE
    import pypdf
    monkeypatch.setattr(pypdf, 'PdfReader', lambda *_a, **_k: reader)

    status = client._extract_pdf_text_with_status({}, 'm')

    assert called == [], 'a readable PDF must not spend a vision call'
    assert status['ocred'] == 0
    assert _dates_in(status['text']) == list(DATES)


def test_ocr_is_bounded_by_pages_and_images():
    client = _client()
    calls = []
    client._ocr_image_bytes = lambda *_a, **_k: calls.append(1) or 'text'

    class FakeImage:
        # 800x800 white PNG, comfortably over the logo floor.
        def __init__(self):
            from PIL import Image
            buf = io.BytesIO()
            Image.new('RGB', (800, 800), 'white').save(buf, format='PNG')
            self.data = buf.getvalue()
            self.name = 'im.png'

    class FakePage:
        images = [FakeImage() for _ in range(4)]

    class FakeReader:
        pages = [FakePage() for _ in range(20)]

    client._ocr_pdf_page_images(FakeReader(), 'big.pdf')
    assert len(calls) == client._PDF_OCR_MAX_IMAGES


def test_tiny_images_are_skipped_so_a_crest_costs_nothing():
    client = _client()
    calls = []
    client._ocr_image_bytes = lambda *_a, **_k: calls.append(1) or 'text'

    class Crest:
        def __init__(self):
            from PIL import Image
            buf = io.BytesIO()
            Image.new('RGB', (64, 64), 'white').save(buf, format='PNG')
            self.data = buf.getvalue()
            self.name = 'crest.png'

    class Page:
        images = [Crest()]

    class Reader:
        pages = [Page()]

    assert client._ocr_pdf_page_images(Reader(), 'x.pdf') == ''
    assert calls == []


def test_a_fax_scan_is_re_encoded_rather_than_dropped():
    """CCITT/TIFF is how some school copiers export. Those are exactly the
    scans whose dates we want, so convert instead of refusing."""
    from PIL import Image
    import sms_media
    client = _client()
    tiff = Image.new('RGB', (800, 800), 'white')
    tiff.format = 'TIFF'
    raw, ctype = client._pdf_image_for_ocr(tiff, b'original-tiff-bytes')
    assert ctype in sms_media.SUPPORTED_IMAGE_TYPES
    assert raw and raw != b'original-tiff-bytes'


def test_jpeg_and_png_pages_ride_through_untouched():
    from PIL import Image
    client = _client()
    for fmt, expected in (('JPEG', 'image/jpeg'), ('PNG', 'image/png')):
        img = Image.new('RGB', (800, 800), 'white')
        img.format = fmt
        raw, ctype = client._pdf_image_for_ocr(img, b'bytes')
        assert (raw, ctype) == (b'bytes', expected)


def test_the_brake_stops_the_spend(monkeypatch):
    client = _client()
    client._ocr_image_bytes = lambda *_a, **_k: 'should not be called'
    monkeypatch.setenv('PDF_PICTURE_OCR_ENABLED', '0')
    assert client._ocr_pdf_page_images(_reader(_picture_pdf_bytes()), 'c.pdf') == ''


def test_the_brake_is_off_by_default_meaning_reading_is_on(monkeypatch):
    GmailClient = _real_gmail_client().GmailClient
    monkeypatch.delenv('PDF_PICTURE_OCR_ENABLED', raising=False)
    assert GmailClient._pdf_picture_ocr_enabled() is True
    for off in ('0', 'false', 'no', 'off', 'OFF'):
        monkeypatch.setenv('PDF_PICTURE_OCR_ENABLED', off)
        assert GmailClient._pdf_picture_ocr_enabled() is False
    for on in ('1', 'true', 'yes', ''):
        monkeypatch.setenv('PDF_PICTURE_OCR_ENABLED', on)
        assert GmailClient._pdf_picture_ocr_enabled() is True


def test_an_attached_photo_of_a_calendar_reads_by_default(monkeypatch):
    """Same founder ask, same switch: an attached picture's dates are often
    the only copy. Inline body images stay on their own opt-in flag."""
    client = _client()
    seen = []
    import sms_media
    client._ocr_image_outcome = lambda raw, ctype, allow_vision=False, **_kw: (
        seen.append(allow_vision) or sms_media.OcrOutcome(
            sms_media.STATUS_TEXT,
            text='First Day of School: September 9, 2026', attempts=1))
    client._collect_image_parts = lambda payload, out: out.append(
        {'filename': 'calendar.jpg', 'mimeType': 'image/jpeg',
         'body': {'size': 400000, 'attachmentId': 'a'}})
    client._part_image_data = lambda _p, _m: 'ZGF0YQ=='
    monkeypatch.delenv('PDF_PICTURE_OCR_ENABLED', raising=False)
    monkeypatch.delenv('GMAIL_INLINE_IMAGE_OCR_ENABLED', raising=False)

    out = client._extract_image_attachments({}, 'msg')

    assert 'September 9' in out
    assert seen == [True], 'an attached picture must reach the vision engine'


def test_inline_body_images_still_need_their_own_flag(monkeypatch):
    client = _client()
    collected = []
    client._collect_image_parts = lambda payload, out: None
    client._collect_inline_image_parts = lambda payload, out: collected.append(1)
    monkeypatch.delenv('PDF_PICTURE_OCR_ENABLED', raising=False)
    monkeypatch.delenv('GMAIL_INLINE_IMAGE_OCR_ENABLED', raising=False)

    assert client._extract_image_attachments({}, 'msg') == ''
    assert collected == [], (
        'the attachment switch must not turn on the high-volume inline path')
