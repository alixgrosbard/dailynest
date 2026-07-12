"""RENDER CONTRACT — the pre-send assembled-email lint (digest_lint.py) plus the
GOLDEN-SHAPE CI that is the by-tonight guarantee (founder order, 2026-07-12).

Two layers:

  1. GOLDEN SHAPES — five synthetic account shapes x both render variants
     (prod + new) are rendered through the REAL pipeline seam
     (DigestSender._generate_html_v2, the same seam tests/test_design_refresh_
     variant.py uses) and asserted to lint ZERO violations. Any future render
     change that breaks an assembled email — a dropped affordance, a count that
     stops matching the rows, an empty section — fails one of these before it
     can ship.

  2. PER-RULE UNIT TESTS — each of R1..R8 gets a positive (clean → no finding)
     and a negative (a hand-built broken HTML → exactly that finding), so the
     lint itself can't silently rot.
"""
import os
import re
import sys
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import digest_lint as dl
from digest_sender import DigestSender


# ---------------------------------------------------------------------------
# Pipeline harness (mirrors tests/test_design_refresh_variant.py::_FullStubDB)
# ---------------------------------------------------------------------------
class _FullStubDB:
    """Broad DB stand-in for a full _generate_html_v2 render: get_* returns an
    empty list, everything else returns None. The render is fail-open on the DB
    methods it can't reach, which is exactly what we want for a shape lint."""
    def __getattr__(self, name):
        if name.startswith('get_'):
            return lambda *a, **k: []
        return lambda *a, **k: None


def _sender(variant='prod'):
    s = DigestSender(None, 'https://dailynest.io', _FullStubDB(), user_id='u-test')
    s._render_variant = variant
    # The On-your-list undated section is founder/env-gated in prod; force it on
    # so the heavy shape actually exercises the count-bearing eyebrow (R2).
    s._force_todo_surface = True
    return s


def _d(days_out):
    """An ISO datetime `days_out` days from now, inside the 30-day render horizon."""
    return (datetime.now() + timedelta(days=days_out)).strftime('%Y-%m-%d 09:00')


def _iso(days_out):
    return (datetime.now() + timedelta(days=days_out)).strftime('%Y-%m-%d')


# ---------------------------------------------------------------------------
# The five golden account shapes. Every item carries an id + gmail_id so its
# row renders with a real affordance link (Dismiss / See email) — a row with
# neither is itself an R1 defect, not a shape we want to bless.
# ---------------------------------------------------------------------------
def _shape_empty_quiet():
    return {'events': [], 'action_items': [], 'items_to_bring': [],
            'schedule_changes': [], 'coming_up': []}


def _shape_light():
    return {
        'events': [{'title': 'Field Day', 'date': _d(2), 'child': 'Jack',
                    'id': 'ev-1', 'gmail_id': 'g1'}],
        'action_items': [
            {'task': 'Sign the field-trip form', 'deadline': _iso(4),
             'child': 'Jack', '_action_id': 'a1', 'gmail_id': 'g2'},
            {'task': "RSVP to Russell's birthday party", 'deadline': None,
             'child': 'Family', '_action_id': 'a2', 'gmail_id': 'g3',
             'parent_actionable': '1'},
        ],
        'items_to_bring': [], 'schedule_changes': [], 'coming_up': []}


def _shape_heavy():
    events = [{'title': f'Practice {i}', 'date': _d(1 + i % 20),
               'child': ['Jack', 'Lyla'][i % 2], 'id': f'ev-{i}',
               'gmail_id': f'ge{i}'} for i in range(9)]
    dated_actions = [{'task': f'Sign form {i}', 'deadline': _iso(2 + i % 20),
                      'child': ['Jack', 'Lyla'][i % 2], '_action_id': f'da-{i}',
                      'gmail_id': f'gd{i}'} for i in range(8)]
    undated = [{'task': f'RSVP to party {i}', 'deadline': None,
                'child': 'Family', '_action_id': f'ua-{i}', 'gmail_id': f'gu{i}',
                'parent_actionable': '1'} for i in range(8)]
    return {'events': events, 'action_items': dated_actions + undated,
            'items_to_bring': [], 'schedule_changes': [], 'coming_up': []}


def _shape_four_kid():
    kids = ['Jack', 'Lyla', 'Ben', 'Ava']
    return {
        'events': [{'title': f"{k}'s activity", 'date': _d(1 + i),
                    'child': k, 'id': f'ev-{i}', 'gmail_id': f'g{i}'}
                   for i, k in enumerate(kids)],
        'action_items': [{'task': f"Pack {k}'s bag", 'deadline': _iso(1 + i),
                          'child': k, '_action_id': f'a{i}', 'gmail_id': f'ga{i}'}
                         for i, k in enumerate(kids)],
        'items_to_bring': [], 'schedule_changes': [], 'coming_up': []}


def _shape_unknown_pill_less():
    # child = None → the attribution-blank rule renders the row pill-less (never
    # an 'Unknown' or 'Family' chip). R7 asserts no 'Unknown' pill leaked.
    return {
        'events': [{'title': 'All-School Picnic', 'date': _d(3), 'child': None,
                    'id': 'ev-1', 'gmail_id': 'g1'}],
        'action_items': [{'task': 'Return the library books', 'deadline': _iso(5),
                          'child': None, '_action_id': 'a1', 'gmail_id': 'g2'}],
        'items_to_bring': [], 'schedule_changes': [], 'coming_up': []}


_GOLDEN_SHAPES = {
    'empty_quiet': _shape_empty_quiet,
    'light': _shape_light,
    'heavy': _shape_heavy,
    'four_kid': _shape_four_kid,
    'unknown_pill_less': _shape_unknown_pill_less,
}


# ===========================================================================
# GOLDEN-SHAPE CI — the by-tonight guarantee
# ===========================================================================
def test_golden_shapes_lint_clean_all_combinations():
    """Five account shapes x both variants = ten assembled digests. Each must
    lint ZERO violations. This is the regression floor: a render change that
    breaks any assembled email trips here before it ships."""
    failures = []
    for name, build in _GOLDEN_SHAPES.items():
        for variant in ('prod', 'new'):
            s = _sender(variant)
            html = s._generate_html_v2(build(), 25)
            violations = dl.lint_digest_html(html, {'variant': variant})
            if violations:
                failures.append(
                    f'{name}/{variant}: '
                    + '; '.join(f"{v['rule']}({v['detail']})" for v in violations))
    assert not failures, 'render contract violations in golden shapes:\n' + '\n'.join(failures)


def test_golden_heavy_actually_exercises_on_your_list_count():
    """Guard the guard: the heavy shape must really render a count-bearing
    'On your list' eyebrow in the new variant, or R2 is being skipped silently
    and the golden pass above is hollow for that rule."""
    html = _sender('new')._generate_html_v2(_shape_heavy(), 25)
    assert '<!--dn-onlist:' in html


def test_golden_shapes_render_rows():
    """Sanity: the non-empty shapes actually produce rendered rows (so R1's
    'every row has an affordance' assertion isn't vacuously true)."""
    for name in ('light', 'heavy', 'four_kid', 'unknown_pill_less'):
        html = _sender('prod')._generate_html_v2(_GOLDEN_SHAPES[name](), 25)
        assert html.count('<!--dn-row-->') >= 1, name


# ===========================================================================
# PER-RULE UNIT TESTS  (positive = clean, negative = the one finding)
# ===========================================================================
def _rules(violations):
    return {v['rule'] for v in violations}


# --- R1 AFFORDANCE FLOOR ---------------------------------------------------
def test_r1_positive_row_with_affordance_is_clean():
    html = ('<!--dn-row--><!--dn-acts:1--><td>Field Day '
            '<a href="https://dailynest.io/x">See email</a></td>')
    assert 'R1_AFFORDANCE_FLOOR' not in _rules(dl.lint_digest_html(html, {}))


def test_r1_negative_row_with_zero_affordances_flags():
    html = '<!--dn-row--><!--dn-acts:0--><td>Field Day (no links)</td>'
    assert 'R1_AFFORDANCE_FLOOR' in _rules(dl.lint_digest_html(html, {}))


# --- R2 COUNT COHERENCE ----------------------------------------------------
def test_r2_positive_eyebrow_matches_rows():
    # eyebrow says 2 open, two rows render → coherent.
    html = ('<!--dn-eyebrow--><!--dn-onlist:2--><div>On your list</div>'
            '<!--dn-row--><!--dn-acts:1--><td><a href="https://x">a</a></td>'
            '<!--dn-row--><!--dn-acts:1--><td><a href="https://x">b</a></td>'
            '<!--dn-showmore:3-->')
    assert 'R2_COUNT_COHERENCE' not in _rules(dl.lint_digest_html(html, {}))


def test_r2_negative_eyebrow_disagrees_with_rows():
    # eyebrow says 6 open but only two rows render → mismatch.
    html = ('<!--dn-eyebrow--><!--dn-onlist:6--><div>On your list</div>'
            '<!--dn-row--><!--dn-acts:1--><td><a href="https://x">a</a></td>'
            '<!--dn-row--><!--dn-acts:1--><td><a href="https://x">b</a></td>')
    assert 'R2_COUNT_COHERENCE' in _rules(dl.lint_digest_html(html, {}))


def test_r2_negative_disagrees_with_pipeline_intent():
    # eyebrow == rows, but the pipeline intended a different open count.
    html = ('<!--dn-eyebrow--><!--dn-onlist:2--><div>On your list</div>'
            '<!--dn-row--><!--dn-acts:1--><td><a href="https://x">a</a></td>'
            '<!--dn-row--><!--dn-acts:1--><td><a href="https://x">b</a></td>')
    assert 'R2_COUNT_COHERENCE' in _rules(
        dl.lint_digest_html(html, {'expected_open_count': 5}))


# --- R3 NO EMPTY SECTION ---------------------------------------------------
def test_r3_positive_section_with_a_row_is_clean():
    html = ('<!--dn-eyebrow--><div>This week</div>'
            '<!--dn-row--><!--dn-acts:1--><td><a href="https://x">a</a></td>')
    assert 'R3_NO_EMPTY_SECTION' not in _rules(dl.lint_digest_html(html, {}))


def test_r3_negative_eyebrow_followed_by_eyebrow_flags():
    html = ('<!--dn-eyebrow--><div>This week</div>'
            '<!--dn-eyebrow--><div>Looking ahead</div>'
            '<!--dn-row--><!--dn-acts:1--><td><a href="https://x">a</a></td>')
    assert 'R3_NO_EMPTY_SECTION' in _rules(dl.lint_digest_html(html, {}))


def test_r3_allows_content_only_section_without_rows():
    # A section whose body is a real content block (week strip / proof line) but
    # no item rows is legitimate — not flagged.
    html = ('<!--dn-eyebrow--><div>On deck this week</div>'
            '<div>' + ('Mon Tue Wed Thu Fri weekly overview strip content ' * 2)
            + '</div>'
            '<!--dn-eyebrow--><div>Today</div>'
            '<!--dn-row--><!--dn-acts:1--><td><a href="https://x">a</a></td>')
    assert 'R3_NO_EMPTY_SECTION' not in _rules(dl.lint_digest_html(html, {}))


# --- R4 NO PREVIEW ARTIFACTS ----------------------------------------------
def test_r4_positive_scheduled_send_clean():
    html = '<div>Field Day is on Tuesday.</div>'
    assert 'R4_NO_PREVIEW_ARTIFACTS' not in _rules(dl.lint_digest_html(html, {}))


def test_r4_negative_scheduled_send_has_ab_prefix():
    html = '<div>NEW version &middot; Your daily briefing</div>'
    assert 'R4_NO_PREVIEW_ARTIFACTS' in _rules(
        dl.lint_digest_html(html, {'is_preview': False}))


def test_r4_preview_send_allows_ab_prefix():
    html = '<div>NEW version &middot; Your daily briefing</div>'
    assert 'R4_NO_PREVIEW_ARTIFACTS' not in _rules(
        dl.lint_digest_html(html, {'is_preview': True}))


def test_r4_negative_new_variant_leaks_ongoing_label():
    html = '<div>RSVP to the party</div><div>Ongoing</div>'
    assert 'R4_NO_PREVIEW_ARTIFACTS' in _rules(
        dl.lint_digest_html(html, {'variant': 'new'}))


# --- R5 LIVE HREFS ---------------------------------------------------------
def test_r5_positive_https_href_clean():
    html = '<a href="https://dailynest.io/add/123">Add to calendar</a>'
    assert 'R5_LIVE_HREFS' not in _rules(dl.lint_digest_html(html, {}))


def test_r5_negative_dead_hash_href():
    html = '<a href="#">See email</a>'
    assert 'R5_LIVE_HREFS' in _rules(dl.lint_digest_html(html, {}))


def test_r5_negative_empty_href():
    html = '<a href="">See email</a>'
    assert 'R5_LIVE_HREFS' in _rules(dl.lint_digest_html(html, {}))


def test_r5_negative_non_https_href():
    html = '<a href="http://dailynest.io/x">link</a>'
    assert 'R5_LIVE_HREFS' in _rules(dl.lint_digest_html(html, {}))


def test_r5_allows_mailto_and_tel():
    html = ('<a href="mailto:hi@dailynest.io">reply</a>'
            '<a href="tel:+15551234567">call</a>')
    assert 'R5_LIVE_HREFS' not in _rules(dl.lint_digest_html(html, {}))


# --- R6 NO TEMPLATE LEAKS --------------------------------------------------
def test_r6_positive_clean_copy():
    html = '<div>RSVP to Russell\'s party by Friday.</div>'
    assert 'R6_NO_TEMPLATE_LEAKS' not in _rules(dl.lint_digest_html(html, {}))


def test_r6_negative_jinja_leak():
    html = '<div>Hello {{ first_name }}, your briefing is ready.</div>'
    assert 'R6_NO_TEMPLATE_LEAKS' in _rules(dl.lint_digest_html(html, {}))


def test_r6_negative_none_leak():
    html = "<div>RSVP for None 's party</div>"
    assert 'R6_NO_TEMPLATE_LEAKS' in _rules(dl.lint_digest_html(html, {}))


def test_r6_nan_does_not_false_positive_on_words():
    # 'Hannah' and 'finance' contain the substring 'nan' but must not flag.
    html = '<div>Hannah has a finance meeting.</div>'
    assert 'R6_NO_TEMPLATE_LEAKS' not in _rules(dl.lint_digest_html(html, {}))


def test_r6_marker_digits_never_read_as_leak():
    # The zero-pixel markers carry digits/None-adjacent tokens in comments; the
    # visible-text pass strips comments first, so they never trip R6.
    html = ('<!--dn-row--><!--dn-acts:0--><!--dn-onlist:3-->'
            '<div>Field Day</div>')
    assert 'R6_NO_TEMPLATE_LEAKS' not in _rules(dl.lint_digest_html(html, {}))


# --- R7 SENTINEL PILLS -----------------------------------------------------
def test_r7_positive_no_unknown_pill():
    html = '<span style="background:#DCE7FB;">Jack</span>'
    assert 'R7_SENTINEL_PILLS' not in _rules(dl.lint_digest_html(html, {}))


def test_r7_negative_unknown_pill_flags():
    html = '<span style="background:#DCE7FB;">Unknown</span>'
    assert 'R7_SENTINEL_PILLS' in _rules(dl.lint_digest_html(html, {}))


# --- R8 STRUCTURE SANITY ---------------------------------------------------
def test_r8_positive_balanced_structure():
    html = ('<table><tr><td><a href="https://x">a</a></td></tr></table>')
    assert 'R8_STRUCTURE_SANITY' not in _rules(dl.lint_digest_html(html, {}))


def test_r8_negative_unclosed_table():
    html = '<table><tr><td>orphan</td></tr>'
    assert 'R8_STRUCTURE_SANITY' in _rules(dl.lint_digest_html(html, {}))


def test_r8_negative_unclosed_anchor():
    html = '<table></table><a href="https://x">no close'
    assert 'R8_STRUCTURE_SANITY' in _rules(dl.lint_digest_html(html, {}))


# --- fail-open contract ----------------------------------------------------
def test_lint_never_raises_on_garbage():
    for junk in (None, '', 123, '<a href=', '<!--dn-row-->' * 3):
        # Must return a list, never raise.
        assert isinstance(dl.lint_digest_html(junk, {}), list)


def test_lint_returns_empty_for_none_html():
    assert dl.lint_digest_html(None, {}) == []
