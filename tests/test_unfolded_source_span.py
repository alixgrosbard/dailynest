"""unfolded_source false-positive class (heather.n.soffer hold 91, 2026-07-07).

A camp email's 12 same-day rows were LEGITIMATELY consolidated into one-row-per-
day multi-day spans keyed under DIFFERENT dates. The gate grouped parsed_data by
(src, original-date); that key rendered 0 rows, so it fell back to the RAW data
count (12) and held a digest that rendered perfectly.

Fix: when rendered==0 for a (src,date), require NO rendered/fold trace for the
src under ANY date AND no hide record before falling back to the raw count. The
visible-wall path (>= threshold actually rendered) is untouched.
"""
import hashlib

import digest_safety_gate as gate


SRC = 'bb4705fc70e1'


def _src_tag(src, date):
    """The data-dn-src attribute a rendered row carries for (src, date)."""
    return f'<div data-dn-src="{gate._row_src_token(src, date)}">row</div>'


def _fold_tag(src, date):
    return f'<div data-dn-fold="{gate._fold_marker(src, date)}">folded</div>'


def _events(src, date, n, **extra):
    rows = []
    for i in range(n):
        r = {'gmail_id': src, 'date': date, 'title': f'Camp item {i}'}
        r.update(extra)
        rows.append(r)
    return {'events': rows, 'action_items': []}


def _find(html, pd):
    return gate.check_unfolded_source(html, pd)


# --------------------------------------------------- hold 91: consolidation span

def test_hold91_shape_does_not_hold():
    # 12 data rows keyed under 2026-07-06; the render shows 1 row each for OTHER
    # dates (Jul 7/8/10) from the SAME src — a clean consolidation-into-span.
    pd = _events(SRC, '2026-07-06', 12)
    html = ('<html>'
            + _src_tag(SRC, '2026-07-07')
            + _src_tag(SRC, '2026-07-08')
            + _src_tag(SRC, '2026-07-10')
            + '</html>')
    assert _find(html, pd) == []          # no wall — rendered under other dates


def test_hold91_folded_under_other_date_does_not_hold():
    pd = _events(SRC, '2026-07-06', 12)
    html = '<html>' + _fold_tag(SRC, '2026-07-07') + '</html>'
    assert _find(html, pd) == []          # fold marker for the src is enough


# --------------------------------------------------- true visible wall still holds

def test_visible_wall_still_holds():
    pd = _events(SRC, '2026-07-06', 6)
    # 6 rows of THIS (src,date) actually rendered -> a real wall.
    html = '<html>' + (_src_tag(SRC, '2026-07-06') * 6) + '</html>'
    findings = _find(html, pd)
    assert len(findings) == 1
    assert findings[0].check_id == 'unfolded_source'


# --------------------------------------------------- genuine un-instrumented explosion

def test_uninstrumented_explosion_still_holds():
    pd = _events(SRC, '2026-07-06', 12)
    # No data-dn-src / data-dn-fold trace for the src anywhere, no hides.
    html = '<html><div>unrelated content</div></html>'
    findings = _find(html, pd)
    assert len(findings) == 1
    assert findings[0].check_id == 'unfolded_source'


def test_no_html_still_holds_on_explosion():
    pd = _events(SRC, '2026-07-06', 12)
    findings = _find('', pd)              # no html at all -> data-count fallback
    assert len(findings) == 1


# --------------------------------------------------- hidden pile does not hold

def test_hidden_pile_does_not_hold():
    # The judge hid all 12 -> hidden_at set, nothing rendered. Not a wall.
    pd = _events(SRC, '2026-07-06', 12, hidden_at='2026-07-07 09:00:00')
    html = '<html><div>other</div></html>'
    assert _find(html, pd) == []


def test_below_threshold_never_holds():
    pd = _events(SRC, '2026-07-06', 5)   # < UNFOLDED_SOURCE_MIN
    assert _find('<html></html>', pd) == []
