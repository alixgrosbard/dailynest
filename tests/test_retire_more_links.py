"""Retire the un-clicked overflow links (2026-06-05, founder).

The two "+N more ..." links nobody clicks are retired: "+N more like this -> See
all" (sender-cluster group survivor) and "+N more on your family timeline". The
underlying TIME-DISTANCE clipping (caps + byte-cap, furthest-future first) stays --
we just stop hiding items behind a dead link. Items show; size is controlled by
clipping the furthest-out items, not by a link.
"""
from digest_sender import DigestSender


def _ds():
    s = DigestSender.__new__(DigestSender)
    s.db = None
    s.user_id = None
    s.base_url = 'https://dailynest.io'
    s._render_variant = 'prod'
    s._cached_user_email = ''
    s._v2_active_section_label = None
    return s


def test_overflow_link_is_retired():
    s = _ds()
    assert s._v2_overflow_link(5) == ''
    assert s._v2_overflow_link(0) == ''


def test_group_more_like_this_not_rendered():
    s = _ds()
    ev = {'title': 'Ramapo Country Day Camp', 'child': 'Lucie',
          'date': '2026-06-22', 'start_time': '2026-06-22',
          '_group_more_count': 8}
    html = s._v2_render_event_row(ev)
    assert 'more like this' not in html
    assert 'See all' not in html
    # the event itself still renders
    assert 'Ramapo Country Day Camp' in html
