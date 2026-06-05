"""Folded camp logistics must be VISIBLE in the merged row (2026-06-05, founder).

When consolidation folds a bus / packing facet into a survivor camp row, the detail
is preserved in `_folded_lines`. The event-row renderer shows them as a tinted
sub-line so the bus pickup time / packing list don't vanish (the description
subtitle only renders one sentence)."""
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


def test_event_row_renders_folded_lines():
    s = _ds()
    ev = {'title': 'Ramapo Camp starts', 'child': 'Family', 'date': '2026-06-29',
          'description': 'Ramapo Country Day Camp summer session for Jack and Lucie.',
          '_folded_lines': ['Bus 13: pick-up 8:00 AM at 79th St.',
                            'Bring: 2 bathing suits, 2 towels, sunscreen']}
    html = s._v2_render_event_row(ev)
    assert 'Bus 13: pick-up 8:00 AM at 79th St.' in html
    assert 'Bring: 2 bathing suits' in html
    assert 'Ramapo Camp starts' in html


def test_event_row_no_folded_lines_is_clean():
    s = _ds()
    ev = {'title': 'Soccer practice', 'child': 'Jack', 'date': '2026-06-12'}
    html = s._v2_render_event_row(ev)
    assert 'Soccer practice' in html  # renders normally, no folded block
