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


def test_substantial_plaintext_is_kept_not_regressed():
    """When text/plain carries the full content (not a teaser), keep it — we
    don't want to flip every normal email to the html2text rendering."""
    full_plain = ("Dear families, "
                  + ("the spring concert is on May 30 at 6pm in the auditorium. " * 12)).strip()
    assert len(full_plain) >= 600
    html = "<html><body><p>" + full_plain + "</p></body></html>"
    body = _client()._extract_body(_multipart(full_plain, html))
    assert body == full_plain
