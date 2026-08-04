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

VARIANTS = ('prod', 'new')


@pytest.fixture
def tmp():
    d = tempfile.mkdtemp()
    yield d
    shutil.rmtree(d, ignore_errors=True)


def _sender(tmp, variant):
    from database import Database
    db = Database(db_path=os.path.join(tmp, 't.db'))
    uid = db.create_user(f'{variant}@example.com', f'g-{variant}', 'Test Parent')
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

@pytest.mark.parametrize('variant', VARIANTS)
def test_row_title_selector_matches_in_both_variants(tmp, variant):
    titles = _titles(_render(_sender(tmp, variant)))
    assert titles, (
        f'_ROW_TITLE_RE matched ZERO rows in the {variant!r} render — the '
        'selector has drifted off the renderer again and every title-based '
        'gate check is inert on this variant.')
    for expected in ('soccer practice', 'piano recital', 'book fair'):
        assert expected in titles, (
            f'{expected!r} rendered as a row but _ROW_TITLE_RE did not '
            f'capture it in the {variant!r} render; captured: {titles}')


@pytest.mark.parametrize('variant', VARIANTS)
def test_action_rows_are_visible_to_the_row_title_selector(tmp, variant):
    """Action rows are a SECOND row-title producer with its own markup, so
    covering only event rows would leave half the selector unpinned."""
    assert 'return the permission slip' in _titles(_render(_sender(tmp, variant))), (
        f'action rows are invisible to _ROW_TITLE_RE in the {variant!r} render')


@pytest.mark.parametrize('variant', VARIANTS)
def test_date_label_selector_matches_in_both_variants(tmp, variant):
    labels = _date_labels(_render(_sender(tmp, variant)))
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


@pytest.mark.parametrize('variant', VARIANTS)
def test_date_label_selector_does_not_eat_section_eyebrows(tmp, variant):
    """The section eyebrow (Today / This Week / Coming Up) is the same
    uppercase Nunito treatment at 2.4px tracking rather than 1.6px. Capturing
    it would inject a fake 'date' into the title-repeat keys and silently
    re-scope every check downstream."""
    html = _render(_sender(tmp, variant))
    eyebrows = {m.group(0) for m in gate._EYEBROW_SPLIT_RE.finditer(
        gate._strip_invisible(html))}
    assert eyebrows, 'fixture rendered no section eyebrows — widen it'
    for label in _date_labels(html):
        assert 'this week' not in label.lower()
        assert 'coming up' not in label.lower()


@pytest.mark.parametrize('variant', VARIANTS)
def test_row_title_selector_does_not_capture_the_hero(tmp, variant):
    """The hero summary is Fraunces at a row-title size but lives in a <p>.
    _HERO_RE owns it; capturing it as a row would let a hero line collide
    with a real row title in the repeat counter."""
    for title in _titles(_render(_sender(tmp, variant))):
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

    hero = ("<p style=\"font-family:'Fraunces',Georgia,serif;font-weight:400;"
            "font-size:17px;line-height:1.6;color:#4a4a52;\">Hero line</p>")
    assert not gate._ROW_TITLE_RE.search(hero)

    cell = ("<td style=\"font-family:'Fraunces',Georgia,serif;font-size:17px;"
            "font-weight:400;color:#1a1a1f;\">Footer cell</td>")
    assert not gate._ROW_TITLE_RE.search(cell)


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
