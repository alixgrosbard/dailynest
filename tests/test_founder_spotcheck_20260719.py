"""Founder spot-check regressions, 2026-07-19 evening: 2 of 4 sampled digests
had titles cut mid-thought with no ellipsis; the week strip almost never
rendered because it ignored the stored week (coming_up).
"""
import os
import sys

os.environ.setdefault('SECRET_KEY', 't')
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from digest_sender import DigestSender


def _sender():
    s = DigestSender.__new__(DigestSender)
    s._is_new_variant = lambda: True
    return s


RILEY = ('Notify Camp Ramaquois which week(s) Riley will be out '
         '(if enrolled in 6- or 7-week session and not yet communicated)')
HAMPTON = ('Hampton Country Day Camp: Color Explosion - who can come dressed '
           'head to toe in their favorite color for a messy morning')


def test_founder_examples_render_whole():
    """Both real-world truncation reports render byte-identical now (they fit
    the raised cap)."""
    s = _sender()
    assert s._v2_new_title_cap(RILEY) == RILEY
    assert s._v2_new_title_cap(HAMPTON) == HAMPTON


def test_a_cut_title_always_shows_ellipsis():
    """The contract: no truncation may masquerade as a complete sentence. Any
    title the cap changes MUST end with '...'."""
    s = _sender()
    long_title = (
        'Complete and return the seventeen-page welcome packet with '
        'insurance card copies, immunization records, two emergency '
        'contacts, the signed code of conduct, and the photo release '
        'form to the front office before the first day together with the '
        'after-school pickup authorization, bus waiver, media-release '
        'addendum, and the completed sports-physical packet the athletic '
        'office will not accept a copy of'
    )
    assert len(long_title) > s._NEW_TITLE_SOFT_CAP
    out = s._v2_new_title_cap(long_title)
    assert out != long_title
    assert out.endswith('...')
    # And it never ends on a dangling connector before the ellipsis.
    last_word = out[:-3].strip().split()[-1].lower().strip(',;:()')
    assert last_word not in ('the', 'a', 'an', 'to', 'of', 'and', 'with', 'if')


def test_short_titles_untouched():
    s = _sender()
    assert s._v2_new_title_cap('Golf Lesson') == 'Golf Lesson'


def test_week_strip_reads_stored_coming_up_items():
    """The strip must draw bars from the STORED week (coming_up) — the bucket
    the digest body actually renders — not only same-morning parses."""
    from datetime import date, timedelta
    import datetime as dt
    s = _sender()
    today = dt.datetime.now()
    parsed = {
        'events': [],
        'action_items': [],
        'coming_up': [{
            'title': 'Soccer practice',
            'start_time': today.strftime('%Y-%m-%d') + ' 16:00',
            'child_name': 'Riley',
        }],
    }
    s._v2_now_local = lambda: today
    html = s._v2_week_strip_html(parsed)
    assert html, 'strip must render when the stored week has a dated item'
    assert 'Riley' in html


def test_week_strip_still_suppressed_when_week_truly_empty():
    import datetime as dt
    s = _sender()
    s._v2_now_local = lambda: dt.datetime.now()
    assert s._v2_week_strip_html(
        {'events': [], 'action_items': [], 'coming_up': []}) == ''
