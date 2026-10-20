"""GmailClient._extract_body must read the RICHER of the text/plain vs
text/html alternatives, not blindly take text/plain first.

Real customer issue (Samantha R. / Dalton, 2026-05-31): Dalton's weekly
"Sunday Blast" and event announcements are sent via Blackbaud
(myschoolemails.com) as multipart/alternative — a thin "Can't view this?
Click here" text/plain teaser PLUS the real content in text/html. The old
code took text/plain first and stopped, so we ingested the teaser and
extracted ZERO events from newsletters that actually contained ~50 dated
items. Confirmed against the real .eml: the HTML body compacts to ~16K chars
with ~50 month-day phrases; the plain teaser has none.

NOTE: tests/conftest.py mocks the `gmail_client` module (its Google deps
aren't import-safe in CI), so we load the REAL module here by file path and
skip if its deps aren't available in this environment.
"""
import base64
import importlib.util
import os
import sys

import pytest

_REAL = None


def _real_gmail_client():
    global _REAL
    if _REAL is None:
        path = os.path.join(os.path.dirname(__file__), '..', 'gmail_client.py')
        spec = importlib.util.spec_from_file_location('gmail_client_real_test', path)
        mod = importlib.util.module_from_spec(spec)
        try:
            spec.loader.exec_module(mod)
        except Exception as e:  # deps (bs4/googleapiclient/html2text) unavailable
            pytest.skip(f"real gmail_client not importable here: {type(e).__name__}: {e}")
        _REAL = mod
    return _REAL


def _b64(s):
    return base64.urlsafe_b64encode(s.encode('utf-8')).decode('ascii')


def _client():
    return _real_gmail_client().GmailClient.__new__(_real_gmail_client().GmailClient)


def _multipart(plain, html):
    parts = []
    if plain is not None:
        parts.append({'mimeType': 'text/plain', 'body': {'data': _b64(plain)}})
    if html is not None:
        parts.append({'mimeType': 'text/html', 'body': {'data': _b64(html)}})
    return {'mimeType': 'multipart/alternative', 'parts': parts}


TEASER_PLAIN = "Having trouble viewing this email? Click here to view it in your browser."
RICH_HTML = """<html><body>
  <h1>Dalton Sunday Blast</h1>
  <h2>K-6 Field Day</h2>
  <p>Please join us for Field Day on Wednesday, May 27 at 9:00 AM on the East River fields.</p>
  <h2>End-of-Year Chess Social</h2>
  <p>RSVP for the Chess Social on Friday, June 5. Pizza provided.</p>
  <h2>PA Volunteer Breakfast</h2>
  <p>The PA Volunteer Thank You Breakfast is on June 2 at 8:30 AM.</p>
</body></html>"""


def test_teaser_plaintext_does_not_hide_rich_html():
    """The bug: a teaser text/plain must NOT win over a rich text/html."""
    body = _client()._extract_body(_multipart(TEASER_PLAIN, RICH_HTML))
    assert 'Field Day' in body
    assert 'Chess Social' in body
    assert 'June 2' in body
    assert body.strip() != TEASER_PLAIN


def test_plaintext_only_still_used():
    body = _client()._extract_body(_multipart("Real plain content here.", None))
    assert body == "Real plain content here."


def test_html_only_still_converted():
    body = _client()._extract_body(_multipart(None, RICH_HTML))
    assert 'Field Day' in body


def test_single_part_html_uses_same_prose_as_html_alternative():
    """Direct HTML must not hand CSS colors or markup to fact editors."""
    html = (
        '<html><head><style>.payment {color: black; background: white;}'
        '</style></head><body><p>Pay the trip fee by October 20.</p>'
        '<p><a href="https://school.example/pay">Payment form</a></p>'
        '</body></html>')
    client = _client()
    body = client._extract_body(
        {'mimeType': 'text/html', 'body': {'data': _b64(html)}})
    assert body == client._extract_body(_multipart(None, html))
    assert 'Pay the trip fee by October 20.' in body
    assert 'https://school.example/pay' in body
    assert '<html' not in body and '<style' not in body
    assert 'background' not in body and 'black' not in body
    # Raw HTML remains available separately for link and image readers.
    assert client._extract_raw_html(
        {'mimeType': 'text/html', 'body': {'data': _b64(html)}}) == html


def test_single_part_plain_text_keeps_literal_words_and_comparisons():
    plain = 'Bring a white shirt. Pay < $40 only if attending.'
    assert _client()._extract_body({
        'mimeType': 'text/plain', 'body': {'data': _b64(plain)}
    }) == plain


def test_single_part_nested_table_keeps_dates_and_requirements():
    body = _client()._extract_body({
        'mimeType': 'text/html', 'body': {'data': _b64(NESTED_TABLE_HTML)}
    })
    assert 'September 16' in body
    assert 'Room 204' in body
    assert 'Bring your questions' in body
    assert '<table' not in body


def test_substantial_plaintext_is_kept_not_regressed():
    """When text/plain carries the full content (not a teaser), keep it — we
    don't want to flip every normal email to the html2text rendering."""
    full_plain = ("Dear families, "
                  + ("the spring concert is on May 30 at 6pm in the auditorium. " * 12)).strip()
    assert len(full_plain) >= 600
    html = "<html><body><p>" + full_plain + "</p></body></html>"
    body = _client()._extract_body(_multipart(full_plain, html))
    assert body == full_plain


# --- Week-grid calendar linearization (FIX 3, September audit) ---------------
#
# html2text's default body_width=78 wraps long lines, which shreds a week-grid
# calendar table so a "Tuesday | September 9 | Back-to-School Night..." row
# wraps mid-cell and the date lands lines away from its event text. The parser
# then drops the date or mis-dates the event (a confidently WRONG-dated item is
# arguably worse than a drop). body_width=0 + pad_tables=True keeps each row a
# coherent line.

# A vertical day / date / event grid with cells long enough to trigger the
# default 78-char wrap. Only reachable via text/html (no plain part) so the
# extractor uses the html2text path under test.
WEEK_GRID_HTML = """<html><body>
<h2>Room 204 — Week of September 8</h2>
<table border="1">
<tr><td>Tuesday</td><td>September 9</td><td>Back-to-School Night at 6:30 PM in
the auditorium. Please review the fall reading packet beforehand and bring any
questions you have for Ms. Rivera about the year ahead.</td></tr>
<tr><td>Thursday</td><td>September 11</td><td>Picture Day. Order forms went home
Monday; return the sealed envelope with exact payment before the first bell.</td></tr>
<tr><td>Friday</td><td>September 12</td><td>Field trip to the Botanical Garden.
Signed permission slip and a bag lunch are due at drop-off, no exceptions.</td></tr>
</table>
</body></html>"""


def _line_with(body, needle):
    for ln in body.splitlines():
        if needle in ln:
            return ln
    return ''


def test_week_grid_date_stays_with_its_event_row():
    """Each date must land on the SAME line as its weekday and event text, so
    the parser can associate them. Under the old body_width=78 wrap these
    separated across lines."""
    body = _client()._extract_body(_multipart(None, WEEK_GRID_HTML))
    # Tuesday's row: weekday, date, and event all on one line.
    row = _line_with(body, 'September 9')
    assert 'Tuesday' in row, f"weekday split from date: {row!r}"
    assert 'Back-to-School Night' in row, f"event split from date: {row!r}"
    # Thursday's row likewise.
    row2 = _line_with(body, 'September 11')
    assert 'Thursday' in row2 and 'Picture Day' in row2, f"row shredded: {row2!r}"
    # Friday's row likewise.
    row3 = _line_with(body, 'September 12')
    assert 'Friday' in row3 and 'Botanical Garden' in row3, f"row shredded: {row3!r}"


def test_non_table_email_not_reflowed_onto_one_line():
    """body_width=0 must not collapse a normal prose newsletter's paragraphs —
    only table rows should become long coherent lines. A plain <p> newsletter
    keeps its content intact and readable."""
    html = ("<html><body>"
            "<h1>Fall Newsletter</h1>"
            "<p>Welcome back, families. Our first event is Back-to-School Night "
            "on September 9 at 6:30 PM in the auditorium.</p>"
            "<p>Picture Day is September 11. Order forms come home Monday.</p>"
            "</body></html>")
    body = _client()._extract_body(_multipart(None, html))
    assert 'September 9' in body
    assert 'Picture Day is September 11' in body
    # No pipe-delimited table artifacts leaked into prose output.
    assert '|---' not in body


# --- Nested-table crash resilience (#270) ------------------------------------
#
# html2text's pad_tables reformatter raises IndexError (reformat_table reads
# lines[0] of an empty table buffer) on some nested-table layouts — the
# standard Mailchimp/Constant Contact email skeleton. Verified on the pinned
# 2024.2.26 and current releases. Before the fallback in _html_to_text, one
# such email aborted the user's ENTIRE scan run (only HttpError is caught
# above _extract_body) and 500'd /admin/email-body. The fix degrades: retry
# without pad_tables, then a BeautifulSoup tag strip — never raise.

# Minimal nested-table shape that triggers the IndexError in pad_tables.
NESTED_TABLE_HTML = ("<html><body>"
                     "<table><tr><td>"
                     "<table><tr><td>Curriculum Night is September 16 at 6 PM"
                     "</td><td>Room 204</td></tr></table>"
                     "</td><td>Bring your questions</td></tr></table>"
                     "</body></html>")


def test_nested_table_email_does_not_raise():
    """The crash class: extraction must survive a nested-table layout and
    still deliver the email's text to the parser."""
    body = _client()._extract_body(_multipart(None, NESTED_TABLE_HTML))
    assert 'September 16' in body
    assert 'Room 204' in body
    assert 'Bring your questions' in body


def test_nested_table_inside_larger_newsletter_keeps_all_content():
    """A realistic bulk-mail shell: prose + a nested-table calendar. The
    whole email's content must survive, not just the table."""
    html = ("<html><body><p>Dear families, here is this week's schedule.</p>"
            + NESTED_TABLE_HTML.replace('<html><body>', '').replace('</body></html>', '')
            + "<p>Reminder: Picture Day forms are due Friday, September 19.</p>"
            "</body></html>")
    body = _client()._extract_body(_multipart(None, html))
    assert 'Dear families' in body
    assert 'September 16' in body
    assert 'September 19' in body


def test_html_to_text_last_resort_strips_tags():
    """If html2text fails even without pad_tables, the tag-strip fallback
    still returns the text rather than raising."""
    client = _client()

    class _AlwaysBroken:
        def __init__(self, *a, **k):
            raise RuntimeError('simulated html2text failure')

    mod = _real_gmail_client()
    orig = mod.html2text.HTML2Text
    mod.html2text.HTML2Text = _AlwaysBroken
    try:
        out = client._html_to_text('<p>Spirit Day is <b>October 3</b>.</p>')
    finally:
        mod.html2text.HTML2Text = orig
    assert 'Spirit Day' in out
    assert 'October 3' in out
    assert '<b>' not in out
