"""The safety gate's row selectors must see BOTH render variants.

Why this file exists. `_ROW_TITLE_RE` was pinned to `font-size:17px` and
`_DATE_LABEL_RE` to the prod date div's `margin:0 0 6px 0` clause. The new
variant renders row titles at 18px and its date label as a <span> inside the
date+chip top line, with no margin clause. So from the day DIGEST_NEW_LAYOUT
went fleet-wide, both selectors matched NOTHING on a real digest, and every
check built on them (title explosion, title repeat, date scoping) was silently
inert for three weeks.

Nothing caught it because every test in the suite renders the DEFAULT variant.
`_render_variant` defaults to 'prod' in DigestSender.__init__, and no test
anywhere set it to 'new'; the two existing tests that touch `_ROW_TITLE_RE`
(test_compact_mode_tier4, test_hard_fit_tier5) both read a prod render. A
selector can only go blind on a variant no test renders.

So: render through the REAL DigestSender in BOTH variants and assert each
selector matches in each. Markup drift in either variant now fails here
instead of going quiet in production.
"""
import os
import shutil
import sys
import tempfile
from datetime import datetime, timedelta

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import digest_safety_gate as gate
from digest_sender import DigestSender

# (render variant, DIGEST_LAYOUT_REFRESH). The refresh is a third set of row
# markup — 17px/weight 500 titles, kid chip moved onto the title line, row
# hairlines gone — so a selector can go blind on it exactly the way
# _ROW_TITLE_RE went blind on the new variant.
VARIANTS = (('prod', False), ('new', False), ('new', True))


@pytest.fixture
def tmp():
    d = tempfile.mkdtemp()
    yield d
    shutil.rmtree(d, ignore_errors=True)


def _sender(tmp, variant, refresh, monkeypatch):
    from database import Database
    # The env reader, not the admin-preview force attribute — this is the path
    # a real fleet flip takes.
    monkeypatch.setenv('DIGEST_LAYOUT_REFRESH', '1' if refresh else '0')
    db = Database(db_path=os.path.join(tmp, 't.db'))
    # DIGEST_LAYOUT_REFRESH_ALLOWLIST scoping (2026-08-05): the env var alone
    # is no longer enough, the user's email must also be allowlisted. Use the
    # one seeded allowlist email for refresh=True so this still exercises the
    # real fleet-flip path (env on + allowlisted user) rather than silently
    # falling back to unrefreshed markup because a fixture email was never
    # allowlisted.
    email = 'alixgrosbard@gmail.com' if refresh else f'{variant}@example.com'
    uid = db.create_user(email, f'g-{variant}', 'Test Parent')
    s = DigestSender(gmail_client=None, base_url='https://dailynest.io',
                     database=db, user_id=uid)
    s._render_variant = variant
    # Monday 7am so every fixture row is forward-looking (no evening
    # past-time filtering) and the dated rows land on real date labels.
    try:
        from zoneinfo import ZoneInfo
        s._v2_local_now_cache = datetime(2026, 6, 15, 7, 0,
                                         tzinfo=ZoneInfo('America/New_York'))
    except Exception:
        s._v2_local_now_cache = datetime(2026, 6, 15, 7, 0)
    return s


def _render(s):
    """A synthetic digest covering both row-title producers (event rows and
    action rows) and both dated and undated (today) rows."""
    today = s._v2_now_local()

    def d(n):
        return (today + timedelta(days=n)).strftime('%Y-%m-%d')

    parsed = {
        'summary': 'Two things need you this week.',
        'events': [
            {'title': 'Soccer Practice', 'date': d(0), 'child': 'Jack',
             'id': 'ev-1', 'gmail_id': 'gm-1'},
            {'title': 'Piano Recital', 'date': d(3), 'child': 'Lucie',
             'id': 'ev-2', 'gmail_id': 'gm-2'},
            {'title': 'Book Fair', 'date': d(5), 'child': 'Jack',
             'id': 'ev-3', 'gmail_id': 'gm-3'},
        ],
        'action_items': [
            {'task': 'Return the permission slip', 'deadline': d(2),
             'child': 'Jack', 'id': 'ac-1', 'gmail_id': 'gm-4'},
        ],
        'schedule_changes': [], 'items_to_bring': [], 'coming_up': [],
    }
    return s._generate_html_v2(parsed, email_count=6)


def _titles(html):
    cleaned = gate._strip_invisible(html)
    return [t for t in (gate._normalize_title(m.group(1))
                        for m in gate._ROW_TITLE_RE.finditer(cleaned)) if t]


def _date_labels(html):
    cleaned = gate._strip_invisible(html)
    return [m.group(1).strip()
            for m in gate._DATE_LABEL_RE.finditer(cleaned) if m.group(1).strip()]


# --------------------------------------------------------------- the pin

@pytest.mark.parametrize('variant,refresh', VARIANTS)
def test_row_title_selector_matches_in_both_variants(tmp, variant, refresh, monkeypatch):
    titles = _titles(_render(_sender(tmp, variant, refresh, monkeypatch)))
    assert titles, (
        f'_ROW_TITLE_RE matched ZERO rows in the {variant!r} render — the '
        'selector has drifted off the renderer again and every title-based '
        'gate check is inert on this variant.')
    for expected in ('soccer practice', 'piano recital', 'book fair'):
        assert expected in titles, (
            f'{expected!r} rendered as a row but _ROW_TITLE_RE did not '
            f'capture it in the {variant!r} render; captured: {titles}')


@pytest.mark.parametrize('variant,refresh', VARIANTS)
def test_action_rows_are_visible_to_the_row_title_selector(tmp, variant, refresh, monkeypatch):
    """Action rows are a SECOND row-title producer with its own markup, so
    covering only event rows would leave half the selector unpinned."""
    assert 'return the permission slip' in _titles(_render(_sender(tmp, variant, refresh, monkeypatch))), (
        f'action rows are invisible to _ROW_TITLE_RE in the {variant!r} render')


@pytest.mark.parametrize('variant,refresh', VARIANTS)
def test_date_label_selector_matches_in_both_variants(tmp, variant, refresh, monkeypatch):
    labels = _date_labels(_render(_sender(tmp, variant, refresh, monkeypatch)))
    assert labels, (
        f'_DATE_LABEL_RE matched ZERO date labels in the {variant!r} render. '
        'Title-repeat keys are scoped by date label, so with no labels every '
        'dated row collapses onto one key and the check misreads recurrence '
        'as duplication.')
    # Real labels look like "Thu, Jun 18" — not section eyebrows.
    for label in labels:
        assert any(ch.isdigit() for ch in label), (
            f'{label!r} is not a date label; _DATE_LABEL_RE is over-matching '
            f'in the {variant!r} render')


@pytest.mark.parametrize('variant,refresh', VARIANTS)
def test_date_label_selector_does_not_eat_section_eyebrows(tmp, variant, refresh, monkeypatch):
    """The section eyebrow (Today / This Week / Coming Up) is the same
    uppercase Nunito treatment at 2.4px tracking rather than 1.6px. Capturing
    it would inject a fake 'date' into the title-repeat keys and silently
    re-scope every check downstream."""
    html = _render(_sender(tmp, variant, refresh, monkeypatch))
    eyebrows = {m.group(0) for m in gate._EYEBROW_SPLIT_RE.finditer(
        gate._strip_invisible(html))}
    assert eyebrows, 'fixture rendered no section eyebrows — widen it'
    for label in _date_labels(html):
        assert 'this week' not in label.lower()
        assert 'coming up' not in label.lower()


@pytest.mark.parametrize('variant,refresh', VARIANTS)
def test_row_title_selector_does_not_capture_the_hero(tmp, variant, refresh, monkeypatch):
    """The hero summary is Fraunces at a row-title size but lives in a <p>.
    _HERO_RE owns it; capturing it as a row would let a hero line collide
    with a real row title in the repeat counter."""
    for title in _titles(_render(_sender(tmp, variant, refresh, monkeypatch))):
        assert 'need you this week' not in title, (
            f'the hero summary leaked into _ROW_TITLE_RE on {variant!r}')


def test_row_title_selector_matches_both_sizes_but_not_other_elements():
    """Both row-title sizes match; the same Fraunces treatment in a <p> or a
    <td> does not. The <div> anchor is what keeps _HERO_RE and the footer
    table cells out of the row counter."""
    for size in ('17px', '18px'):
        row = (f"<div style=\"font-family:'Fraunces',Georgia,serif;"
               f"font-size:{size};line-height:1.3;color:#1a1a1f;"
               f"font-weight:400;\">Soccer Practice</div>")
        assert gate._ROW_TITLE_RE.search(row), f'{size} row title not matched'

    # DIGEST_LAYOUT_REFRESH renders rows at 17px WEIGHT 500 — a third shape.
    refreshed = ("<div style=\"font-family:'Fraunces',Georgia,serif;"
                 "font-size:17px;line-height:1.35;color:#1a1a1f;"
                 "font-weight:500;letter-spacing:0;\">Soccer Practice</div>")
    assert gate._ROW_TITLE_RE.search(refreshed), (
        'the refresh variant row title is invisible to _ROW_TITLE_RE')

    hero = ("<p style=\"font-family:'Fraunces',Georgia,serif;font-weight:400;"
            "font-size:17px;line-height:1.6;color:#4a4a52;\">Hero line</p>")
    assert not gate._ROW_TITLE_RE.search(hero)

    cell = ("<td style=\"font-family:'Fraunces',Georgia,serif;font-size:17px;"
            "font-weight:400;color:#1a1a1f;\">Footer cell</td>")
    assert not gate._ROW_TITLE_RE.search(cell)


def test_refresh_date_line_drops_the_table_but_keeps_the_selector(tmp, monkeypatch):
    """Under the refresh the chip leaves the date line, so _v2_new_item_top
    emits a bare <div> instead of a two-column table (~210 bytes/row of the
    clip budget). _DATE_LABEL_RE must still capture the label — the <span> it
    anchors on is what has to stay identical, not the wrapper."""
    s = _sender(tmp, 'new', True, monkeypatch)
    refreshed = s._v2_new_item_top('Thu, Jun 18', '')
    assert '<table' not in refreshed, 'the refresh date line still costs a table'
    m = gate._DATE_LABEL_RE.search(refreshed)
    assert m and m.group(1).strip() == 'Thu, Jun 18', (
        f'_DATE_LABEL_RE went blind on the refresh date line: {refreshed!r}')

    # A pill still forces the table — the helper stays correct if a future
    # caller passes one under the refresh.
    assert '<table' in s._v2_new_item_top('Thu, Jun 18', '<span>Jack</span>')

    # Flag off, the table is unconditional.
    monkeypatch.setenv('DIGEST_LAYOUT_REFRESH', '0')
    assert '<table' in s._v2_new_item_top('Thu, Jun 18', '')


# Every marker DIGEST_LAYOUT_REFRESH is supposed to introduce. Flag off, none
# of these may appear in either variant.
REFRESH_MARKERS = (
    'padding:0 0 36px 0',                 # row padding replacing the hairline
    'padding:0 0 28px 0',                 # ...compressed tier
    'width:11px;height:11px',             # the to-do checkbox span
    'background:#FFFFFF',                 # white page + cards
    'white-space:nowrap;vertical-align:',  # per-chip nowrap (the chip fix)
    'font-size:17px;line-height:1.35',    # the refreshed row title
    '>To do',                             # the On-your-list rename
)


@pytest.mark.parametrize('variant', ('prod', 'new'))
def test_flag_off_introduces_no_refresh_markers(tmp, variant, monkeypatch):
    """The load-bearing property of the whole flag, asserted instead of
    hand-checked. _v2_eyebrow, _v2_new_item_top, _v2_title_with_pill and
    _v2_kid_pill are all shared across prod/new/refresh now, so an edit to any
    of them could leak into the shipping render with nothing to catch it."""
    html = _render(_sender(tmp, variant, False, monkeypatch))
    leaked = [m for m in REFRESH_MARKERS if m in html]
    assert not leaked, (
        f'DIGEST_LAYOUT_REFRESH leaked into the {variant!r} render with the '
        f'flag OFF: {leaked}')


def test_refresh_markers_actually_render_when_the_flag_is_on(tmp, monkeypatch):
    """Guards the test above from passing vacuously: if a marker string drifts
    out of the renderer, the flag-off assertion would go quietly green while
    checking nothing."""
    s = _sender(tmp, 'new', True, monkeypatch)
    html = _render(s)
    # The compressed row tier needs 6+ rows and the On-your-list markers need
    # undated to-dos, neither of which this fixture has — those two come off
    # their own producers instead.
    html += s._v2_new_todo_title('Return the slip', '')
    html += s._v2_on_your_list_eyebrow(2)
    missing = [m for m in REFRESH_MARKERS
               if m not in html and m != 'padding:0 0 28px 0']
    assert not missing, (
        f'these refresh markers no longer render, so the flag-off identity '
        f'test is no longer checking them: {missing}')


def test_refresh_leaves_no_horizontal_rule_anywhere_in_a_folded_row(tmp, monkeypatch):
    """The refresh replaces every row divider with whitespace. _v2_sublines_html
    drew its own hairline BETWEEN a row's sub-lines and that row's affordances;
    left ungated it would be the only rule on the page and would sit MID-item,
    so a reader would take it for the item boundary and read the parent's
    + Calendar as the next item's."""
    s = _sender(tmp, 'new', True, monkeypatch)
    action = {
        'task': 'RSVP for the party', 'deadline': '', 'child': 'Jack',
        '_action_id': 'a-1', 'gmail_id': 'gm-1',
        '_sublines': [{'text': 'Bring a swimsuit'},
                      {'text': 'Pickup is at 4pm'}],
    }
    sub = s._v2_sublines_html(action)
    assert '&middot;&nbsp;' in sub, 'fixture rendered no sub-lines — widen it'
    assert 'height:1px' not in sub and '#E4DCD0' not in sub, (
        f'the refresh still draws a mid-item hairline: {sub!r}')

    monkeypatch.setenv('DIGEST_LAYOUT_REFRESH', '0')
    assert '#E4DCD0' in s._v2_sublines_html(action), (
        'the divider must survive with the flag off')


def test_refresh_chip_column_wraps_without_stranding_the_separator(tmp, monkeypatch):
    """Two kids render two full chips (the +N collapse starts at 3, and hiding
    a kid's name is the wrong trade). The column can no longer nowrap, or its
    min-content is both chips summed — which starves the title column and, on
    the real digest, pushes the whole page into horizontal scroll at 320px from
    a 10-character name pair.

    Two things have to hold once it CAN wrap, both measured in Chromium:
      * each chip carries its own nowrap, so one name never breaks mid-name
        (this, not a max-width on the cell, is the whole mechanism — table
        cells in auto layout ignore max-width in Blink, which is what Gmail
        web and Gmail Android render with);
      * the separator is bound to the chip that FOLLOWS it, or it strands on
        the previous line as "Jack ." with "Lucie" orphaned below (42 of 49
        name/viewport combinations before the binding, 0 after).

    Chips stacking when the title needs the room is the accepted cost;
    founder chose it over the squeeze + overflow (2026-08-04).
    """
    s = _sender(tmp, 'new', True, monkeypatch)
    pills = s._v2_kid_pill('Mary Kate,Sebastian', valign=2)
    row = s._v2_title_with_pill('<div>Spring Concert</div>', pills)

    td = row.split('<td style="')[2].split('"')[0]
    assert 'white-space:nowrap' not in td, (
        'nowrap on the chip column stops two chips from ever stacking')
    assert 'max-width' not in td, (
        'max-width on a table cell is inert in Blink — dead CSS, keep it out')

    # Separator bound forward into a nowrap wrapper, never free-floating.
    assert '<span style="white-space:nowrap;"><span style="color:#C9C2B5' in pills, (
        f'the separator is not bound to the chip that follows it: {pills!r}')
    assert pills.count('white-space:nowrap;') == 3, (
        'expected one nowrap per chip plus the separator wrapper')

    # 3+ kids (the +N path) goes through the same join, so the class is fixed
    # rather than the two-kid instance.
    plus = s._v2_kid_pill('Bodie,Lyla,Wren', valign=2)
    assert '<span style="white-space:nowrap;"><span style="color:#C9C2B5' in plus

    monkeypatch.setenv('DIGEST_LAYOUT_REFRESH', '0')
    plain_pills = s._v2_kid_pill('Mary Kate,Sebastian', valign=2)
    plain = s._v2_title_with_pill('<div>Spring Concert</div>', plain_pills)
    assert 'white-space:nowrap;">' in plain.split('<td style="')[2]
    assert 'white-space' not in plain_pills, (
        'flag off, chips carry no nowrap and the separator floats — the '
        'original bytes')


def test_refresh_todo_checkbox_leaves_no_residue_in_the_title_key(tmp, monkeypatch):
    """The refresh puts an empty <span> checkbox glyph inside the to-do title
    div. _normalize_title strips `<span ...>...</span>` and nothing else, so
    the glyph MUST stay a span — any other tag would leave markup in the
    title-repeat key for every to-do row fleet-wide."""
    s = _sender(tmp, 'new', True, monkeypatch)
    html = s._v2_new_todo_title('Return the permission slip', '')
    assert '<span' in html, 'the refresh checkbox glyph did not render'
    m = gate._ROW_TITLE_RE.search(html)
    assert m, 'the refresh to-do title is invisible to _ROW_TITLE_RE'
    assert gate._normalize_title(m.group(1)) == 'return the permission slip'


# ------------------------------------------------- known-limitation pin

def test_title_repeat_sibling_false_positive_is_pinned():
    """PINS A KNOWN FALSE POSITIVE — see check_title_repeats' docstring.

    One shared task rendered once per sibling produces two identical row
    titles on the same date in the same section, and check_title_repeats
    reports it as a duplicate. It cannot tell the difference: the kid chip
    sits in a separate <td> outside the captured title div, and
    _normalize_title strips span markup regardless.

    This test asserts the CURRENT (wrong) behavior on purpose. If it starts
    failing, one of two things happened:

      1. Someone taught the check to read kid attribution — the real fix.
         Delete this test and the limitation note, and DIGEST_GATE_STRICT
         becomes safe to consider.
      2. Someone weakened duplicate detection to make the 8 production
         alerts go away. That is NOT the fix; it re-opens the unfolded
         explosion class this check exists to catch. Revert it.

    Until case 1 lands, DIGEST_GATE_STRICT must stay OFF: flipping it would
    hold every multi-kid household's digest with a shared task, forever,
    since PREVIEW_ALLOWLIST is empty.
    """
    def row(title, kid):
        return (
            '<table><tr>'
            '<td><span style="font-family:Nunito,sans-serif;font-size:13px;'
            'font-weight:800;color:#1a1a1f;letter-spacing:1.6px;'
            'text-transform:uppercase;">Thu, Jun 18</span></td>'
            f'<td><span class="kid-pill">{kid}</span></td>'
            '</tr></table>'
            "<div style=\"font-family:'Fraunces',Georgia,serif;font-size:18px;"
            'line-height:1.3;color:#1a1a1f;font-weight:400;letter-spacing:0;">'
            f'{title}</div>')

    task = 'Complete Imagine Swimming registration'
    html = ('<div style="letter-spacing:2.4px;text-transform:uppercase;">'
            'This Week</div>' + row(task, 'Sam') + row(task, 'Caroline'))

    findings = gate.check_title_repeats(html)
    assert [f.check_id for f in findings] == ['title_repeat'], (
        'the sibling shared-task false positive changed shape — read this '
        "test's docstring before touching it")
    assert findings[0].severity == 'major'
