"""P-7 — the date eyebrow above a row title must not emit a dead empty div.

Today/Tomorrow rows have no date label, so the old unconditional eyebrow div
rendered an empty ~6px block that read as uneven spacing next to dated rows.
The eyebrow now returns '' when there is no label.
"""
import datetime

import pytz

from digest_sender import DigestSender


def test_empty_label_emits_nothing():
    assert DigestSender._v2_date_eyebrow('') == ''
    assert DigestSender._v2_date_eyebrow(None) == ''
    assert DigestSender._v2_date_eyebrow('   ') == ''


def test_present_label_emits_div():
    out = DigestSender._v2_date_eyebrow('Saturday, July 11')
    assert out.startswith('<div') and out.endswith('</div>')
    assert 'Saturday, July 11' in out
    assert 'margin:0 0 6px 0' in out


def _event_sender():
    s = DigestSender.__new__(DigestSender)
    s._v2_local_now_cache = pytz.timezone('America/New_York').localize(
        datetime.datetime(2026, 7, 5, 7, 0))
    s.base_url = 'https://dailynest.io'
    s.user_id = None
    s.db = None
    s._v2_compact_mode = False
    return s


def test_row_with_blank_date_label_has_no_eyebrow_div():
    s = _event_sender()
    # Force the date label empty (the Today/Tomorrow case).
    s._v2_format_date = lambda *_a, **_k: ''
    html = s._v2_render_event_row(
        {'title': 'Water Day', 'date': '2026-07-05', 'child': 'Chloe',
         'gmail_id': 'g1'})
    assert 'Water Day' in html
    # No empty uppercase eyebrow div (the muted date style) survives.
    assert 'letter-spacing:1.6px' not in html


def test_row_with_date_label_keeps_eyebrow_div():
    s = _event_sender()
    s._v2_format_date = lambda *_a, **_k: 'Saturday, July 11'
    html = s._v2_render_event_row(
        {'title': 'Recital', 'date': '2026-07-11', 'child': 'Chloe',
         'gmail_id': 'g2'})
    assert 'Saturday, July 11' in html
    assert 'letter-spacing:1.6px' in html
