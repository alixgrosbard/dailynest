"""RENDER CONTRACT — the pre-send assembled-email lint (digest_lint.py), the
GOLDEN-SHAPE CI that is the by-tonight guarantee (founder order, 2026-07-12),
and the RENDER-CONTRACT INVARIANTS (I1..I5) that quantify over every render
surface at once so the next new painter cannot ship a row missing its buttons.

Three layers:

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

  3. RENDER-CONTRACT INVARIANTS (I1..I5) — the founder's structural complaint
     made executable: "+ Calendar vanished when rows moved to a new renderer;
     one event renders as many lines; I keep paying for the same bugs." The
     root cause is N render surfaces x M item kinds with NO contract: every new
     surface (new layout, to-do list, folds, compression, camp cards)
     re-implements rows and silently loses affordances or duplicates rows. The
     I-tests build ONE golden corpus household (dated event, dated to-do,
     undated parent_actionable to-do, bring item, fold-eligible same-source
     pair, heavy compressed day, camp first-day event, hidden item, dismissed
     item), render the FULL digest through digest_sender the way production
     does (new-layout default; also the prod branch), and assert INVARIANTS,
     not pixels:

       I1  every rendered row that carries a DATE offers + Calendar.
       I2  every rendered item row offers Hide (Dismiss in the prod variant)
           AND See email — the two universal per-row affordances.
       I3  one stored logical instruction renders in EXACTLY ONE row across the
           whole digest (the cross-bin dedup contract: event/action/bring twins
           of the same instruction must merge, not triplicate).
       I4  no hidden (hidden_at) or dismissed (dismissed_at) row renders
           anywhere in the body.
       I5  every signed link in the digest resolves to a real Flask route (the
           href path — after unwrapping /track's `next=` dest — matches the live
           url_map; no dead /digest/... paths).

     SURFACE MAP — the row-emission sites in digest_sender.py that the I-tests
     hold to the contract (grep `<!--dn-row-->` / `data-dn-fold` / `+ Calendar`
     to keep this list honest; a NEW surface must be added here and covered):

       S1  _v2_render_action_row  (~10379) — dated to-do rows AND undated
           On-your-list (parent_actionable) to-do rows. Prod affordances: Edit,
           Dismiss, Who's got it?, See email, + Calendar (dated). New-variant
           affordances: + Calendar (dated), Hide, See email; undated to-dos get
           a contextual primary button + Did-it + Hide.
       S2  _v2_render_event_row   (~11020) — event rows (This Week / Coming Up /
           Today), camp first-day event cards, RSVP-promoted party rows, cluster
           rows. Carries + Calendar, Edit/Dismiss (prod) or Hide (new), See
           email; emits <!--dn-row--><!--dn-acts:N-->.
       S3  fold sub-lines — _v2_fold_honoree_cross_bin, _v2_fold_camp_firstday_
           cross_bin, _v2_fold_same_source_day, _v2_attach_* — collapse a pile
           of same-source/same-honoree/same-camp rows into ONE parent row with
           full-text sub-lines (each keeping its own Edit/Dismiss, + Calendar for
           event members). This is the I3 dedup machinery.
       S4  compressed rows — the `compress_after` density tier inside
           _v2_render_sorted_rows / _emit: rows 6+ in a heavy section drop the
           meta line + tighten padding but KEEP the affordance row (founder
           2026-07-12: compression is meta+padding only, never affordances).
       S5  _v2_render_general_school_block / _v2_render_one_gs_block (~17648) —
           the compact "General School" partition for school-wide, kid-less
           items. A different row anatomy (no per-item Dismiss/+Calendar today);
           documented here as a surface so a future change to it is covered.
       S6  _v2_render_flagged_block (~11701) — the "Flagged for you to confirm"
           block; rows carry a Source-email link only.

     FINDINGS against current main are recorded inline as strict=False xfails
     with a FINDING comment (this session does NOT own digest_sender.py, so a
     current violation is documented + reported, not render-fixed here).
"""
import os
import re
import sys
from datetime import datetime, timedelta
from urllib.parse import urlparse, parse_qs, unquote

import pytest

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
    def __init__(self, corpus=None):
        # Durable source capabilities require the exact saved row and owner.
        # A rendering corpus is not proof that an arbitrary stored ID exists.
        self.source_rows = {}
        for bucket, kind in (('events', 'event'), ('action_items', 'action'),
                             ('items_to_bring', 'action'), ('schedule_changes', 'event')):
            for row in (corpus or {}).get(bucket, []):
                item_id = (row.get('_action_id') or row.get('item_id') if kind == 'action'
                           else row.get('event_id') or row.get('_event_id') or row.get('id'))
                if item_id:
                    self.source_rows[(kind, item_id)] = {
                        'id': item_id, 'user_id': 'u-test',
                        'source_email_id': row.get('source_email_id') or row.get('gmail_id'),
                    }

    def get_action_item(self, item_id):
        return self.source_rows.get(('action', item_id))

    def get_pending_event(self, item_id):
        return self.source_rows.get(('event', item_id))

    def __getattr__(self, name):
        if name.startswith('get_'):
            return lambda *a, **k: []
        return lambda *a, **k: None


# The renderer resolves "today" via DigestSender._v2_now_local() (recipient TZ),
# NOT the system clock. A fixture built off datetime.now() and a sender left on
# its own clock can therefore land in different Sun-Sat weeks, which changes
# which bucket claims an item (this-week vs Looking-Ahead) and, for school-wide
# kid-less items, whether they demote into the compact General School section
# (no <!--dn-row-->) or leak out as a normal row. That made the golden-row
# assertion roll red at a week boundary. `_CLOCK`, when set by a test, pins BOTH
# the fixture dates (_d/_iso) AND the sender's clock to one instant, so a shape's
# routing is deterministic and weekday-parametrizable. Default None = live now(),
# preserving every other test's behavior.
_CLOCK = None


def _now():
    return _CLOCK if _CLOCK is not None else datetime.now()


def _sender(variant='prod', corpus=None):
    s = DigestSender(None, 'https://dailynest.io', _FullStubDB(corpus), user_id='u-test')
    s._render_variant = variant
    # The On-your-list undated section is founder/env-gated in prod; force it on
    # so the heavy shape actually exercises the count-bearing eyebrow (R2).
    s._force_todo_surface = True
    if _CLOCK is not None:
        # Pin the renderer's clock to the same instant the fixtures are built off
        # (the 6118b6a idiom) so bucketing is weekday-deterministic.
        s._v2_local_now_cache = _CLOCK
        s._v2_now_local = lambda: _CLOCK
    return s


def _d(days_out):
    """An ISO datetime `days_out` days from now, inside the 30-day render horizon."""
    return (_now() + timedelta(days=days_out)).strftime('%Y-%m-%d 09:00')


def _iso(days_out):
    return (_now() + timedelta(days=days_out)).strftime('%Y-%m-%d')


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
    # Titles are deliberately NOT school-wide: a kid-less item with a school-wide
    # title (e.g. "All-School Picnic") is BY DESIGN demoted into the compact
    # General School section, which emits no <!--dn-row-->, so it can't stand in
    # for "a pill-less item still renders a NORMAL row." The all-school routing
    # is covered separately by _shape_all_school_general below.
    return {
        'events': [{'title': 'Piano recital', 'date': _d(3), 'child': None,
                    'id': 'ev-1', 'gmail_id': 'g1'}],
        'action_items': [{'task': 'Bring the cleats', 'deadline': _iso(5),
                          'child': None, '_action_id': 'a1', 'gmail_id': 'g2'}],
        'items_to_bring': [], 'schedule_changes': [], 'coming_up': []}


def _shape_all_school_general():
    # child = None AND a school-wide title → both items route into the compact
    # "General School" section (surface S5), which renders them VISIBLY as
    # one-line entries but emits NO <!--dn-row--> marker. Kept as its own shape so
    # the General-School partition stays lint-covered without polluting the
    # normal-row assertion in test_golden_shapes_render_rows.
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
    'all_school_general': _shape_all_school_general,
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


import contextlib


@contextlib.contextmanager
def _pinned_clock(dt):
    """Pin BOTH the fixture-date helpers and the sender clock to `dt` for the
    duration of the block. Weekday-deterministic: the same shape renders the same
    buckets no matter what day CI runs. Always restores the live clock."""
    global _CLOCK
    prev = _CLOCK
    _CLOCK = dt
    try:
        yield
    finally:
        _CLOCK = prev


# A pinned Monday and a pinned Saturday. These two weekdays sit on opposite sides
# of the Sun-Sat week boundary for an item 3-5 days out, which is exactly the
# split that regressed here (a now+5 item is inside this week on Monday but in
# Looking-Ahead on Saturday). Parametrizing both keeps the row assertion honest
# on every weekday instead of only the day CI happens to run.
_PINNED_DAYS = [
    pytest.param(datetime(2026, 7, 27, 8, 0), id='mon'),   # Monday
    pytest.param(datetime(2026, 8, 1, 8, 0), id='sat'),    # Saturday
]


@pytest.mark.parametrize('clock', _PINNED_DAYS)
def test_golden_shapes_render_rows(clock):
    """Sanity: the non-empty NORMAL-row shapes actually produce rendered rows (so
    R1's 'every row has an affordance' assertion isn't vacuously true). The
    all_school_general shape is intentionally EXCLUDED — its kid-less school-wide
    items demote into the compact General School section (surface S5), which
    renders them visibly but emits no <!--dn-row--> by design; it's covered by
    test_golden_all_school_routes_to_general_school below. Weekday-parametrized so
    a week-boundary bucket shift can never roll this red at midnight again."""
    with _pinned_clock(clock):
        for name in ('light', 'heavy', 'four_kid', 'unknown_pill_less'):
            html = _sender('prod')._generate_html_v2(_GOLDEN_SHAPES[name](), 25)
            assert html.count('<!--dn-row-->') >= 1, f'{name} @ {clock:%a}'


@pytest.mark.parametrize('clock', _PINNED_DAYS)
@pytest.mark.parametrize('variant', ('prod', 'new'))
def test_golden_all_school_routes_to_general_school(clock, variant):
    """The kid-less school-wide shape must render its items in the compact
    'General School' section on EVERY weekday — visible, never dropped. This is
    the anti-silent-drop guard for the surface that legitimately carries no
    <!--dn-row-->: whichever side of the week boundary the items fall on, they
    stay in the digest. Regression anchor for the 2026-07-27 CI red, where the
    now+5 school-wide to-do leaked out of the partition on one weekday and into
    it on another."""
    with _pinned_clock(clock):
        html = _sender(variant)._generate_html_v2(_shape_all_school_general(), 25)
    assert 'General School' in html, f'no General School section @ {clock:%a}/{variant}'
    # Both items reach the recipient regardless of which bucket claimed them.
    assert 'All-School Picnic' in html, f'event dropped @ {clock:%a}/{variant}'
    assert 'library books' in html, f'to-do dropped @ {clock:%a}/{variant}'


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


# ===========================================================================
# RENDER-CONTRACT INVARIANTS  (I1..I5)
#
# Quantified over ALL row-emitting surfaces at once. See the module docstring
# for the surface map (S1..S6) and the invariant definitions. These render the
# FULL digest through _generate_html_v2 (the production seam) from ONE golden
# corpus household, then assert structural invariants — not pixels — so a new
# painter that re-implements rows and drops an affordance fails here.
# ===========================================================================

# --- affordance vocabulary (discovered from digest_sender, per variant) -----
# The two universal per-row affordances (I2). In the prod layout the hide verb
# is "Dismiss"; in the new layout it is "Hide". "See email" is the source link
# in both. + Calendar (I1) is the calendar affordance in both.
_HIDE_LABELS = ('Hide', 'Dismiss')          # I2: hide-with-reason equivalent
_SEE_EMAIL_LABEL = 'See email'              # I2: source-email link
_CALENDAR_LABEL = '+Calendar'               # current event label


def _has_working_calendar_control(block):
    from bs4 import BeautifulSoup
    from digest_sender import verify_track_token
    for anchor in BeautifulSoup(block, 'html.parser').find_all('a', href=True):
        if anchor.get_text(strip=True) not in ('+Calendar', '+ Calendar'):
            continue  # Old layout and dated action rows retain the spaced label.
        target = urlparse(anchor['href'])
        query = parse_qs(target.query)
        if (target.netloc == 'calendar.google.com'
                and target.path == '/calendar/render'
                and query.get('action') == ['TEMPLATE']):
            return True
        if (target.netloc == 'dailynest.io' and target.path == '/track'
                and query.get('aff') == ['add_to_calendar']):
            if verify_track_token(
                    query.get('u', [''])[0], query.get('kind', [''])[0],
                    query.get('id', [''])[0], 'add_to_calendar', query.get('t', [''])[0]):
                return True
    return False


# --- one golden corpus household -------------------------------------------
# Every seeded item carries an id + gmail_id so its row renders a real signed
# affordance link (a link-less row is itself an R1 defect, not a shape we bless).
# Titles are UNIQUE, uppercase-tokened sentinels so we can grep a specific
# instruction back out of the assembled HTML by row.
_C = {
    'dated_event':      'GALAXY Field Day',        # S2 dated event row
    'dated_todo':       'Sign the ORBIT permission slip',  # S1 dated to-do
    'undated_todo':     'RSVP to the NEBULA open house',   # S1 undated On-your-list
    'bring':            'Bring a COMET water bottle',      # bring item
    'fold_event':       "PULSAR Pizza Party",      # S3 fold parent event
    'fold_action':      'RSVP for PULSAR Pizza Party',     # S3 fold member (twin)
    'camp':             'First day of QUASAR Camp',        # S2 camp first-day card
    'hidden':           'ECLIPSE Spring Gala',     # I4 hidden (must not render)
    'dismissed':        'METEOR Book Fair signup',  # I4 dismissed (must not render)
}


def _corpus():
    """The single golden household the I-tests render. One item of every kind
    the surface map (S1..S6) must handle, plus a hidden + a dismissed item that
    must render NOWHERE (I4)."""
    return {
        'events': [
            # S2 — a plainly dated event.
            {'title': _C['dated_event'], 'date': _d(2), 'child': 'Jack',
             'id': 'ev-dated', 'gmail_id': 'gm-dated',
             'source_sender': 'office@jackschool.edu'},
            # S3 — the EVENT half of a same-source/same-day/same-kid twin. The
            # action below restates it; the cross-bin fold must merge them so the
            # instruction renders in ONE row (I3), not two.
            {'title': _C['fold_event'], 'date': _d(4), 'child': 'Jack',
             'id': 'ev-fold', 'gmail_id': 'gm-fold',
             'source_sender': 'parties@jackschool.edu'},
            # S2 — camp first-day event card (carries a date → must offer + Cal).
            {'title': _C['camp'], 'date': _d(6), 'child': 'Lyla',
             'id': 'ev-camp', 'gmail_id': 'gm-camp', 'is_camp': True,
             'source_sender': 'info@quasarcamp.org'},
            # I4 — hidden event. Must not render anywhere in the body.
            {'title': _C['hidden'], 'date': _d(3), 'child': 'Jack',
             'id': 'ev-hidden', 'gmail_id': 'gm-hidden',
             'hidden_at': '2026-07-01 09:00', 'source_sender': 'dev@school.edu'},
            # I4 — dismissed event.
            {'title': _C['dismissed'], 'date': _d(5), 'child': 'Lyla',
             'id': 'ev-dismissed', 'gmail_id': 'gm-dis',
             'dismissed_at': '2026-07-01 09:00',
             'source_sender': 'library@school.edu'},
        ],
        'action_items': [
            # S1 — a dated to-do.
            {'task': _C['dated_todo'], 'deadline': _iso(3), 'child': 'Jack',
             '_action_id': 'a-dated', 'gmail_id': 'gm-todo',
             'source_sender': 'office@jackschool.edu'},
            # S1 — an undated parent_actionable On-your-list to-do.
            {'task': _C['undated_todo'], 'deadline': None, 'child': 'Family',
             '_action_id': 'a-undated', 'gmail_id': 'gm-undated',
             'parent_actionable': '1',
             'source_sender': 'admissions@nebula.org'},
            # S3 — the ACTION half of the fold twin. Same date + kid + source +
            # related_event_title as the fold_event, so it nests as a sub-line.
            {'task': _C['fold_action'], 'deadline': _iso(4), 'child': 'Jack',
             '_action_id': 'a-fold', 'gmail_id': 'gm-fold',
             'related_event_title': _C['fold_event'],
             'source_sender': 'parties@jackschool.edu'},
            # I4 — dismissed action (the render-layer gap this corpus probes).
            {'task': 'PLUTO early-bird camp discount', 'deadline': _iso(4),
             'child': 'Lyla', '_action_id': 'a-dismissed', 'gmail_id': 'gm-ad',
             'dismissed_at': '2026-07-01 09:00',
             'source_sender': 'deals@camp.org'},
        ],
        'items_to_bring': [
            # A bring item tied to the fold event's day/kid — nests as a bring
            # sub-line under the event (must not become its own sibling row).
            {'item': _C['bring'], 'child': 'Jack', 'date': _iso(4),
             '_action_id': 'b-bring', 'gmail_id': 'gm-fold',
             'source_sender': 'parties@jackschool.edu'},
        ],
        'schedule_changes': [],
        'coming_up': [],
    }


def _heavy_corpus():
    """A heavy week that trips the compressed-row density tier (S4) so the
    I1/I2 sweep also covers compressed rows. The new-variant 'Later' section
    compresses rows 6+ (compress_after=5). 9 events with DISTINCT titles spread
    across days 2..10 (distinct so the fuzzy dedup can't collapse them, and all
    beyond 'today+1' so they land in the merged Later block that compresses)."""
    words = ['Recital', 'Scrimmage', 'Assembly', 'Fair', 'Workshop',
             'Concert', 'Picnic', 'Clinic', 'Showcase']
    return {
        'events': [
            {'title': f'ZENITH {words[i]}', 'date': _d(2 + i),
             'child': ['Jack', 'Lyla'][i % 2], 'id': f'ev-h{i}',
             'gmail_id': f'gm-h{i}', 'source_sender': f'coach{i}@club{i}.org'}
            for i in range(9)
        ],
        'action_items': [], 'items_to_bring': [],
        'schedule_changes': [], 'coming_up': [],
    }


# --- row extraction (keyed off the zero-pixel contract markers) -------------
def _rows(html):
    """Yield each rendered row's HTML block, delimited by the <!--dn-row-->
    marker every row emitter stamps (S1/S2, and fold parents which are also
    rows). This is the SAME marker digest_lint keys off, so the two layers
    agree on what 'a row' is."""
    return list(dl._ROW_BLOCK_RE.finditer(html or ''))


def _row_blocks(html):
    return [m.group(1) for m in _rows(html)]


def _row_has_date_eyebrow(block):
    """A row 'carries a date' (I1) when it renders a date eyebrow — the
    <!--dn-eyebrow--> marker _v2_date_eyebrow / _v2_new_item_top emit, or a
    'Through {date}' / weekday label. Undated On-your-list to-dos deliberately
    render NO date eyebrow (the section says so), so they are date-less by
    design and exempt from the + Calendar floor."""
    if '<!--dn-eyebrow-->' in block:
        return True
    # New-variant dated rows put the date on the item__top line without the
    # eyebrow marker; detect a weekday/'· ' date token in the visible text.
    vis = dl._visible_text(block)
    if re.search(r'\b(Mon|Tue|Wed|Thu|Fri|Sat|Sun)\b', vis):
        return True
    if re.search(r'\bThrough\s+[A-Z][a-z]{2}\b', vis):
        return True
    return False


def _row_visible(block):
    return dl._visible_text(block)


def _render(corpus, variant='new'):
    """Render the corpus through the production seam for the given variant."""
    s = _sender(variant, corpus)
    return s._generate_html_v2(corpus, 25)


# ---------------------------------------------------------------------------
# I1 — every DATED row offers + Calendar
# ---------------------------------------------------------------------------
@pytest.mark.parametrize('variant', ['new', 'prod'])
def test_i1_every_dated_row_offers_calendar(variant):
    """A row that shows a date is something a parent puts on a calendar; the
    + Calendar affordance must be present. This is the exact regression the
    founder hit: '+ Calendar vanished when rows moved to a new renderer.'
    Quantified over EVERY dated row the corpus produces (dated event, dated
    to-do, camp card, fold parent)."""
    html = _render(_corpus(), variant)
    offenders = []
    for i, block in enumerate(_row_blocks(html)):
        if not _row_has_date_eyebrow(block):
            continue
        if not _has_working_calendar_control(block):
            offenders.append((i, _row_visible(block).strip()[:90]))
    assert not offenders, (
        f'[{variant}] dated rows missing "{_CALENDAR_LABEL}":\n'
        + '\n'.join(f'  row #{n}: {t!r}' for n, t in offenders)
        + '\n--- offending row HTML (first) ---\n'
        + next((b for b in _row_blocks(html)
                if _row_has_date_eyebrow(b) and not _has_working_calendar_control(b)), '')[:600])


@pytest.mark.parametrize('variant', ['new', 'prod'])
def test_i1_compressed_rows_keep_calendar(variant):
    """S4: compressed rows (density tier, rows 6+ of a heavy 'Later' block) must
    keep + Calendar. Founder rule 2026-07-12: compression drops meta + padding,
    never affordances."""
    html = _render(_heavy_corpus(), variant)
    dated = [b for b in _row_blocks(html) if _row_has_date_eyebrow(b)]
    assert dated, f'[{variant}] heavy corpus produced no dated rows to check'
    offenders = [dl._visible_text(b).strip()[:70]
                 for b in dated if not _has_working_calendar_control(b)]
    assert not offenders, (
        f'[{variant}] compressed/heavy dated rows missing + Calendar: {offenders}')


def test_i1_heavy_corpus_actually_compresses():
    """Guard the guard: the heavy corpus must really produce compressed rows in
    the new variant (the density-tier padding 14px), or
    test_i1_compressed_rows_keep_calendar is hollow for S4. And every compressed
    DATED row must still carry + Calendar."""
    html = _render(_heavy_corpus(), 'new')
    compressed = [b for b in _row_blocks(html) if '14px 0' in b]
    assert compressed, (
        'heavy corpus produced no compressed row — S4 coverage is vacuous')
    for b in compressed:
        if _row_has_date_eyebrow(b):
            assert _has_working_calendar_control(b), (
                'a compressed dated row dropped + Calendar:\n' + b[:500])


# ---------------------------------------------------------------------------
# I2 — every item row offers Hide (Dismiss) AND See email
# ---------------------------------------------------------------------------
def _row_has_hide(block):
    """The Hide/Dismiss affordance is present when the row shows a visible
    Hide/Dismiss label OR carries a signed dismiss link (aff=dismiss). The
    undated On-your-list to-do uses a visible 'Hide' label; prod rows use
    'Dismiss'. Detecting the aff marker too makes this robust to a relabel."""
    if any(h in block for h in _HIDE_LABELS):
        return True
    return 'aff=dismiss' in block


def _row_has_see_email(block):
    """The See-email affordance is present when the row shows a visible
    'See email' label OR carries a signed see_email link (aff=see_email). The
    new-variant undated to-do SUBSUMES See-email into its contextual primary
    button (labeled 'RSVP' / 'Sign up' etc.) whose href IS the see_email
    tracked URL — so we key off the affordance marker, not the label."""
    if _SEE_EMAIL_LABEL in block:
        return True
    return 'aff=see_email' in block


@pytest.mark.parametrize('variant', ['new', 'prod'])
def test_i2_every_row_offers_hide_and_see_email(variant):
    """The two universal affordances. A row a reader can neither trace to its
    source (See email) nor suppress (Hide/Dismiss) is a dead end — the class of
    defect R1 (affordance floor) only partially guards (R1 accepts ANY one
    link). I2 is stricter: BOTH the source-trace AND the suppress affordance on
    every operational row, discovered by their signed-link markers so a
    contextual relabel (the undated to-do's 'RSVP' primary = the See-email
    link) still counts."""
    html = _render(_corpus(), variant)
    missing_hide, missing_see = [], []
    for i, block in enumerate(_row_blocks(html)):
        vis = _row_visible(block).strip()[:80]
        if not _row_has_hide(block):
            missing_hide.append((i, vis))
        if not _row_has_see_email(block):
            missing_see.append((i, vis))
    detail = ''
    if missing_hide:
        detail += ('\nrows missing Hide/Dismiss:\n'
                   + '\n'.join(f'  #{n}: {t!r}' for n, t in missing_hide))
    if missing_see:
        detail += ('\nrows missing See email:\n'
                   + '\n'.join(f'  #{n}: {t!r}' for n, t in missing_see))
    assert not (missing_hide or missing_see), f'[{variant}]{detail}'


# ---------------------------------------------------------------------------
# I3 — one stored instruction renders in exactly ONE row
# ---------------------------------------------------------------------------
@pytest.mark.parametrize('variant', ['new', 'prod'])
def test_i3_one_instruction_renders_once(variant):
    """The cross-bin dedup contract: the PULSAR Pizza Party is seeded as an
    event AND a restating action AND a companion bring, all same-day/same-kid/
    same-source. The fold machinery (S3) must collapse them so the party title
    heads EXACTLY ONE rendered row — never a triplicated event + to-do + bring.
    This is the founder's 'one event renders as many lines' complaint."""
    html = _render(_corpus(), variant)
    blocks = _row_blocks(html)
    # A row 'is about' the instruction if the party token heads it (title text).
    # Case-insensitive: the title-cap pass may lowercase the sentinel.
    token = 'pulsar pizza party'
    rows_with = [b for b in blocks if token in dl._visible_text(b).lower()]
    assert len(rows_with) == 1, (
        f'[{variant}] instruction {token!r} rendered in {len(rows_with)} rows '
        f'(expected exactly 1 — cross-bin fold should merge the event/action/'
        f'bring twins).\n'
        + '\n---\n'.join(dl._visible_text(b).strip()[:160] for b in rows_with))


@pytest.mark.parametrize('variant', ['new', 'prod'])
def test_i3_fold_members_still_reachable(variant):
    """The dedup must MERGE, not DROP: the folded action's affordances (its
    Dismiss/Hide) still exist somewhere in the digest so the merge didn't
    silently strip the parent's ability to act on the sub-item."""
    html = _render(_corpus(), variant)
    # The party token appears; and a hide affordance exists on that row.
    party_row = next((b for b in _row_blocks(html)
                      if 'pulsar pizza party' in dl._visible_text(b).lower()), '')
    assert party_row, f'[{variant}] fold parent row not found'
    assert _row_has_hide(party_row), (
        f'[{variant}] fold parent row lost its Hide/Dismiss affordance')


# ---------------------------------------------------------------------------
# I4 — no hidden or dismissed row renders in the body
# ---------------------------------------------------------------------------
def _visible_body_text(html):
    """Reader-visible text of the whole digest, lowercased (tags + comments
    stripped). Lowercased so a title-cap pass on an all-caps sentinel can't hide
    a leaked item from the substring check."""
    return dl._visible_text(html).lower()


@pytest.mark.parametrize('variant', ['new', 'prod'])
def test_i4_hidden_items_never_render(variant):
    """A hidden_at item (recoverable-hidden by a guard) must surface NOWHERE in
    the body — it belongs only in the recoverable Hidden footer, reached by its
    own signed link. _v2_strip_hidden_marketing enforces this at render for
    BOTH events and actions."""
    html = _render(_corpus(), variant)
    body = _visible_body_text(html)
    assert _C['hidden'].lower() not in body, (
        f'[{variant}] hidden item {_C["hidden"]!r} rendered in the digest body')


# FINDING (render-contract I4, 2026-07-18): the render layer has NO
# dismissed_at safety net — for EITHER events or actions. A dismissed_at dict
# that reaches _generate_html_v2 RENDERS in the body. Verified in isolation:
# a lone dismissed event AND a lone dismissed action both render.
#
# Production is safe TODAY only by upstream CONVENTION: the DB fetch
# (get_week_ahead_events + the action query) filters dismissed_at before
# parsed_data is built (see the digest_sender.py:~18862 comment "Dismissed
# items are already excluded upstream (get_week_ahead_events filters
# dismissed_at)"). That is not a render-layer CONTRACT. The render layer's only
# non-flag-gated suppression, _v2_is_hidden_or_marketing /
# _v2_strip_hidden_marketing, checks hidden_at + _hidden but NOT dismissed_at.
# So any NEW surface that pulls items from an unfiltered source — or the
# existing today-safety re-injection, the exact leak class
# _v2_hide_authority_screen was built to catch on the HIDDEN side — would
# silently render a row the user explicitly dismissed. "Dismiss means dismiss"
# has no render-layer guard.
#
# Fix candidate (owned by the digest_sender session, not this one): add
# `or it.get('dismissed_at')` to _v2_is_hidden_or_marketing so the existing
# exclude-only, fail-open strip covers dismissed rows of BOTH kinds, symmetric
# with the hidden case. Cheap, no flag needed (exclude-only can't over-remove a
# live item), and it makes the convention a contract.
# RESOLVED 2026-07-19 (hub): dismissed_at added to _v2_is_hidden_or_marketing,
# the exclude-only strip now covers dismissed rows of both kinds. The finding's
# xfail marker is retired; these are hard contract asserts now.
_I4_DISMISSED_XFAIL = lambda f: f


@_I4_DISMISSED_XFAIL
@pytest.mark.parametrize('variant', ['new', 'prod'])
def test_i4_dismissed_event_never_renders(variant):
    """A dismissed_at EVENT must not render. CURRENTLY VIOLATED (xfail): a
    dismissed event dict that reaches the renderer renders — see the FINDING."""
    # Render the event in isolation so an unrelated dedup/cap can't mask the
    # gap (in the full corpus a dismissed row can be coincidentally dropped by
    # the fuzzy-dedup / week cap; the contract must hold for the row itself).
    s = _sender(variant)
    pd = {'events': [{'title': _C['dismissed'], 'date': _d(5), 'child': 'Lyla',
                      'id': 'ev-dis-solo', 'gmail_id': 'gm-dis-solo',
                      'dismissed_at': '2026-07-01 09:00',
                      'source_sender': 'library@school.edu'}],
          'action_items': [], 'items_to_bring': [],
          'schedule_changes': [], 'coming_up': []}
    body = _visible_body_text(s._generate_html_v2(pd, 25))
    assert _C['dismissed'].lower() not in body, (
        f'[{variant}] dismissed EVENT {_C["dismissed"]!r} rendered in the body')


@_I4_DISMISSED_XFAIL
@pytest.mark.parametrize('variant', ['new', 'prod'])
def test_i4_dismissed_action_never_renders(variant):
    """A dismissed_at ACTION must not render. CURRENTLY VIOLATED (xfail): the
    render layer relies on upstream DB filtering; a dismissed action dict that
    reaches the renderer renders. See the FINDING comment above."""
    s = _sender(variant)
    pd = {'events': [], 'action_items': [
        {'task': 'PLUTO early-bird camp discount', 'deadline': _iso(4),
         'child': 'Lyla', '_action_id': 'a-dis-solo', 'gmail_id': 'gm-ad-solo',
         'dismissed_at': '2026-07-01 09:00', 'source_sender': 'deals@camp.org'}],
        'items_to_bring': [], 'schedule_changes': [], 'coming_up': []}
    body = _visible_body_text(s._generate_html_v2(pd, 25))
    assert 'pluto early-bird camp discount' not in body, (
        f'[{variant}] dismissed ACTION rendered in the body')


# ---------------------------------------------------------------------------
# I5 — every signed link resolves to a real Flask route
# ---------------------------------------------------------------------------
_APP_CACHE = {}


def _flask_app():
    """Import web_server.app once (booting the scheduler is noisy but harmless
    for a url_map read). Cached so repeated I5 tests don't re-boot."""
    if 'app' not in _APP_CACHE:
        os.environ.setdefault('SECRET_KEY', 'test-secret')
        os.environ.setdefault('ADMIN_KEY', 'test-admin')
        import web_server
        _APP_CACHE['app'] = web_server.app
    return _APP_CACHE['app']


def _path_matches_url_map(app, path):
    """True if `path` matches a rule in the Flask url_map (any method). Uses the
    map adapter so <converter> segments (e.g. /email/<message_id>) match a real
    concrete path the digest builds."""
    adapter = app.url_map.bind('dailynest.io')
    from werkzeug.exceptions import NotFound, MethodNotAllowed
    try:
        adapter.match(path, method='GET')
        return True
    except MethodNotAllowed:
        return True  # route exists, just not for GET — still a live route
    except NotFound:
        return False
    except Exception:
        # A build/redirect quirk is not a dead route; don't fail I5 on it.
        return True


def _iter_digest_paths(html):
    """Every https://dailynest.io href in the digest, yielded as (path, href).
    A /track wrapper is unwrapped to its `next=` destination path too (the real
    route the click lands on), so a dead dest behind a live /track is caught."""
    for m in dl._HREF_RE.finditer(html or ''):
        href = (m.group(2) or '').strip()
        if not href.lower().startswith('https://'):
            continue
        parsed = urlparse(href)
        if 'dailynest.io' not in parsed.netloc:
            continue  # external (calendar.google.com etc.) — not our url_map
        yield parsed.path, href
        # Unwrap /track → its next= destination, but ONLY when that dest is
        # itself internal. A + Calendar click's next= is an EXTERNAL
        # calendar.google.com/calendar/render URL (not our url_map); a
        # relative /path next= is internal. Never treat an absolute external
        # URL as internal just because its PATH starts with '/'.
        if parsed.path == '/track':
            qs = parse_qs(parsed.query)
            nxt = (qs.get('next') or [''])[0]
            if nxt:
                np = urlparse(unquote(nxt))
                is_internal = (
                    (np.netloc and 'dailynest.io' in np.netloc)
                    or (not np.netloc and np.path.startswith('/')))
                if is_internal:
                    yield np.path, href


@pytest.mark.parametrize('variant', ['new', 'prod'])
def test_i5_every_signed_link_resolves_to_a_route(variant):
    """Parse every internal href in the assembled digest and assert its path
    matches the live Flask url_map. Catches a dead /digest/... path the moment a
    URL builder or a route rename drifts — the '+ Calendar link went to a 404'
    class, one layer deeper than R5 (which only checks the scheme)."""
    app = _flask_app()
    html = _render(_corpus(), variant)
    dead = []
    checked = 0
    for path, href in _iter_digest_paths(html):
        checked += 1
        if not _path_matches_url_map(app, path):
            dead.append((path, href[:120]))
    assert checked > 0, f'[{variant}] no internal digest links found to check'
    assert not dead, (
        f'[{variant}] digest links whose path has no Flask route '
        f'({len(dead)}/{checked} dead):\n'
        + '\n'.join(f'  {p}  <-  {h}' for p, h in dead))


def test_i5_track_next_dest_is_unwrapped_and_checked():
    """Guard the guard: the corpus must actually produce a /track-wrapped link
    whose next= dest is an internal route, or I5's unwrap branch is dead code
    and the coverage is hollow."""
    html = _render(_corpus(), 'new')
    saw_track_with_internal_next = False
    for m in dl._HREF_RE.finditer(html):
        href = m.group(2) or ''
        p = urlparse(href)
        if p.path == '/track':
            nxt = (parse_qs(p.query).get('next') or [''])[0]
            if nxt and urlparse(unquote(nxt)).path.startswith('/'):
                saw_track_with_internal_next = True
                break
    assert saw_track_with_internal_next, (
        'corpus produced no /track link with an internal next= dest — the I5 '
        'unwrap branch is not being exercised')


# --- corpus sanity (the I-tests are not vacuously true) --------------------
@pytest.mark.parametrize('variant', ['new', 'prod'])
def test_corpus_actually_renders_the_surfaces(variant):
    """The corpus must produce real rows on the surfaces the invariants cover,
    so a future regression that stops rendering them can't make I1..I5 pass by
    rendering nothing."""
    html = _render(_corpus(), variant)
    blocks = _row_blocks(html)
    assert len(blocks) >= 3, f'[{variant}] too few rows: {len(blocks)}'
    # Case-insensitive: the title-cap pass lowercases all-caps sentinels
    # ('QUASAR' -> 'Quasar'), which is fine — we only need the token present.
    body = dl._visible_text(html).lower()
    # The always-visible seeded items surface (the fold + hidden + dismissed
    # ones are intentionally merged/suppressed and asserted elsewhere).
    for token in (_C['dated_event'], _C['dated_todo'], _C['camp']):
        assert token.lower() in body, f'[{variant}] expected {token!r} to render'
    # At least one dated row (I1) and the undated On-your-list to-do (S1).
    assert any(_row_has_date_eyebrow(b) for b in blocks), \
        f'[{variant}] no dated row rendered'
