"""unfolded_source false-positive class #2 — BEYOND RENDER HORIZON
(hold 92, beckykatzdavis 2026-07-09).

A NEW school welcome-packet email minted 7 rows all dated 2026-08-15 (paperwork
deadlines) plus rows on other far dates (Aug 14 - Sep 19). None rendered — Aug 15
is ~5 weeks out, BEYOND the digest's Coming-Up horizon (today +
DIGEST_RENDER_HORIZON_DAYS). The gate saw rendered==0 for the (src, 2026-08-15)
group, found no exemption evidence (no same-src rows rendered under OTHER dates
because ALL that source's rows are beyond horizon; no folds, no hides), and fell
back to the raw data count 7 -> MAJOR -> a false hold. The held HTML itself was
clean.

Fix: exemption (d) — when the group's DATE is strictly beyond
render_horizon_date, the rows were never candidates to render, so a zero-rendered
pile is EXPECTED, not a wall: skip it. A genuine explosion beyond horizon becomes
holdable when its date enters the horizon AND it actually renders a wall (the
visible-wall path, rendered >= threshold, still guards that day).

The four rendered==0 exemptions, pinned here + in test_unfolded_source_span.py:
  (a) same src rendered under OTHER dates (data-dn-src) — hold 91
  (b) same src rendered FOLDED (data-dn-fold) — hold 91
  (c) the pile was HIDDEN (hidden_at)
  (d) the group's date is BEYOND render_horizon_date — hold 92
"""
import digest_safety_gate as gate


SRC = '19f433890ce88819'   # the hold-92 welcome-packet source
HORIZON = '2026-08-08'      # today (2026-07-09) + 30 days
BEYOND = '2026-08-15'       # ~5 weeks out — past the horizon (the hold-92 date)
INSIDE = '2026-07-20'       # ~11 days out — well within the horizon


def _events(src, date, n, **extra):
    rows = []
    for i in range(n):
        r = {'gmail_id': src, 'date': date, 'title': f'Welcome packet form {i}'}
        r.update(extra)
        rows.append(r)
    return {'events': rows, 'action_items': []}


def _find(html, pd, horizon=None):
    return gate.check_unfolded_source(html, pd, render_horizon_date=horizon)


def _src_tag(src, date):
    return f'<div data-dn-src="{gate._row_src_token(src, date)}">row</div>'


# ------------------------------------------------------- hold 92: the exact shape

def test_hold92_beyond_horizon_zero_rendered_does_not_hold():
    # 7 data rows dated beyond the horizon, ZERO rendered, no fold/hide/other-date
    # trace anywhere -> exemption (d): NOT a wall.
    pd = _events(SRC, BEYOND, 7)
    html = '<html><div>a clean digest with no rows from this source</div></html>'
    assert _find(html, pd, horizon=HORIZON) == []


def test_hold92_beyond_horizon_no_html_does_not_hold():
    # Even with no html at all, a beyond-horizon group is exempt (the rows were
    # never render candidates).
    pd = _events(SRC, BEYOND, 7)
    assert _find('', pd, horizon=HORIZON) == []


# ------------------------------------------------------- the true explosion still holds

def test_inside_horizon_zero_rendered_still_holds():
    # SAME shape (7 data rows, zero rendered, no evidence) but dated INSIDE the
    # horizon -> this IS the genuine un-instrumented explosion. Still holds.
    pd = _events(SRC, INSIDE, 7)
    html = '<html><div>no rows from this source</div></html>'
    findings = _find(html, pd, horizon=HORIZON)
    assert len(findings) == 1
    assert findings[0].check_id == 'unfolded_source'


def test_beyond_horizon_but_actually_rendered_wall_still_holds():
    # A beyond-horizon date should not normally render, but IF it somehow renders
    # a real wall (>= threshold rows carrying data-dn-src for THIS src+date), the
    # visible-wall path fires BEFORE exemption (d) is ever consulted. Guards
    # against (d) masking a genuine visible wall.
    pd = _events(SRC, BEYOND, 7)
    html = '<html>' + (_src_tag(SRC, BEYOND) * 7) + '</html>'
    findings = _find(html, pd, horizon=HORIZON)
    assert len(findings) == 1
    assert findings[0].check_id == 'unfolded_source'


# ------------------------------------------------------- horizon boundary

def test_date_equal_to_horizon_is_not_exempt():
    # A date == the cutoff day still renders (the renderer drops only
    # ev_date > horizon), so the boundary day is NOT exempt by (d) — a
    # zero-rendered pile on the cutoff day with no other trace still holds.
    pd = _events(SRC, HORIZON, 7)   # date == cutoff
    html = '<html><div>no rows from this source</div></html>'
    findings = _find(html, pd, horizon=HORIZON)
    assert len(findings) == 1
    assert findings[0].check_id == 'unfolded_source'


def test_date_one_day_past_horizon_is_exempt():
    # One day past the cutoff -> strictly beyond -> exempt.
    from datetime import datetime, timedelta
    one_past = (datetime.strptime(HORIZON, '%Y-%m-%d')
                + timedelta(days=1)).strftime('%Y-%m-%d')
    pd = _events(SRC, one_past, 7)
    html = '<html><div>no rows from this source</div></html>'
    assert _find(html, pd, horizon=HORIZON) == []


# ------------------------------------------------------- no horizon supplied

def test_no_horizon_supplied_falls_back_to_prior_behavior():
    # When no render_horizon_date is passed (defensive: caller failed to derive
    # it), exemption (d) is a no-op and the prior behavior stands — a
    # zero-rendered pile with no other trace still holds. Guarantees the fix
    # can't SILENCE holds when the horizon is missing.
    pd = _events(SRC, BEYOND, 7)
    html = '<html><div>no rows from this source</div></html>'
    findings = _find(html, pd, horizon=None)
    assert len(findings) == 1
    assert findings[0].check_id == 'unfolded_source'


# ------------------------------------------------------- (d) doesn't shadow (a)/(b)

def test_beyond_horizon_but_rendered_under_other_date_still_exempt():
    # A source rendered under a DIFFERENT (near) date is exempt by (a) regardless
    # of (d). Confirms the exemptions compose, not conflict.
    pd = _events(SRC, BEYOND, 7)
    html = '<html>' + _src_tag(SRC, INSIDE) + '</html>'
    assert _find(html, pd, horizon=HORIZON) == []


def test_hold91_shape_still_exempt_with_horizon_present():
    # The hold-91 consolidation shape (rendered under other dates) stays exempt
    # even when a horizon is supplied — the near-date render trace short-circuits
    # before (d).
    pd = _events(SRC, INSIDE, 12)
    html = ('<html>'
            + _src_tag(SRC, '2026-07-21')
            + _src_tag(SRC, '2026-07-22')
            + '</html>')
    assert _find(html, pd, horizon=HORIZON) == []
