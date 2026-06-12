"""Em-dash chokepoint (2026-06-12). House rule: no em-dashes in customer-
visible copy, ever — the audience reads them as AI. _soften_dashes already
covered titles/why/sub-lines/narrative, yet 5 accounts shipped with the
gate's em_dash MAJOR this morning: text that reaches the HTML outside those
sanitized helpers (preheader, schedule-change block text, hero parts,
anything new) had no dash pass.

Fix under test: `_soften_dashes_in_text_nodes` — a final-pass chokepoint at
the end of `_generate_html_v2` that applies the dash softener to TEXT NODES
ONLY (never inside tags/attributes, so URLs and signed links are untouched).
Acceptance: the safety gate's check_em_dash returns clean on a render that
carried em-dashes in any block.
"""
import os
import shutil
import sys
import tempfile
from datetime import timedelta

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import digest_safety_gate as gate
from digest_sender import _soften_dashes_in_text_nodes, DigestSender


@pytest.fixture
def tmp():
    d = tempfile.mkdtemp()
    yield d
    shutil.rmtree(d, ignore_errors=True)


def _sender_with_db(tmp):
    from database import Database
    db = Database(db_path=os.path.join(tmp, 't.db'))
    uid = db.create_user('parent@example.com', 'g-1', 'Test Parent')
    return DigestSender(gmail_client=None, base_url='https://dailynest.io',
                        database=db, user_id=uid)


def _render(s, **overrides):
    today = s._v2_now_local()
    parsed = {'summary': '', 'events': [], 'action_items': [],
              'schedule_changes': [], 'items_to_bring': [], 'coming_up': []}
    parsed.update(overrides)
    return s._generate_html_v2(parsed, email_count=3)


def _assert_clean(html):
    assert gate.check_em_dash(html) == [], (
        'em-dash reached customer-visible copy: '
        + repr([seg for seg in gate._visible_text(html).split('\n')
                if '—' in seg][:3]))


# ------------------------------------------------- unit: the chokepoint fn

def test_text_node_em_dash_softened():
    out = _soften_dashes_in_text_nodes(
        '<div>class size constraints — do not bring siblings</div>')
    assert '—' not in out
    assert 'class size constraints, do not bring siblings' in out


def test_href_urls_are_never_touched():
    url = 'https://example.com/a—b?x=1--2&y=–z'
    out = _soften_dashes_in_text_nodes(
        f'<a href="{url}">See email — details</a>')
    assert url in out, 'dashes inside an href must survive untouched'
    assert 'See email, details' in out


def test_entity_encoded_em_dash_in_text_softened():
    out = _soften_dashes_in_text_nodes('<td>pickup at noon &mdash; gym door</td>')
    assert '&mdash;' not in out and '—' not in out
    assert 'pickup at noon, gym door' in out
    out2 = _soften_dashes_in_text_nodes('<td>3&#8212;5 PM</td>')
    assert '3-5 PM' in out2, 'digit em-dash range becomes a plain hyphen'


def test_style_block_content_untouched():
    css = '<style>.a--b { margin: 0; }</style>'
    out = _soften_dashes_in_text_nodes(css + '<p>recess — moved inside</p>')
    assert '.a--b { margin: 0; }' in out
    assert 'recess, moved inside' in out


def test_double_hyphen_ai_tic_softened():
    out = _soften_dashes_in_text_nodes('<p>Today is a big one -- bring cleats</p>')
    assert 'Today is a big one, bring cleats' in out


# ------------------------------------- full renders, per discovered site

def test_preheader_from_summary_em_dash_clean(tmp):
    """The preheader snippet (hidden div, but visible as Gmail's preview
    text) took parsed_data['summary'] verbatim with no dash pass."""
    s = _sender_with_db(tmp)
    html = _render(s, summary='Busy day ahead — two events for Jack today.')
    _assert_clean(html)


def test_preheader_from_today_action_em_dash_clean(tmp):
    """Preheader branch 2: the first today-action's raw task text."""
    s = _sender_with_db(tmp)
    today = s._v2_now_local().strftime('%Y-%m-%d')
    html = _render(s, action_items=[
        {'task': 'Sign the permission slip — due at drop-off',
         'deadline': today, 'urgency': 'high', 'child': 'Jack'}])
    _assert_clean(html)


def test_schedule_change_block_em_dash_clean(tmp):
    """The schedule-change block rendered sc['change'] with no dash pass
    (and the preheader prefers it too)."""
    s = _sender_with_db(tmp)
    today = s._v2_now_local().strftime('%Y-%m-%d')
    html = _render(s, schedule_changes=[
        {'change': 'Early dismissal — pickup moved to noon', 'date': today,
         'child': 'Jack', 'new_time': '12:00'}])
    _assert_clean(html)
    assert 'Early dismissal, pickup moved to noon' in html


def test_event_rows_and_descriptions_em_dash_clean(tmp):
    s = _sender_with_db(tmp)
    near = (s._v2_now_local() + timedelta(days=2)).strftime('%Y-%m-%d')
    html = _render(s, events=[
        {'title': 'Spring Concert — Lower School', 'date': near,
         'child': 'Jack',
         'description': 'Doors open at 5 — seating is first come.'}])
    _assert_clean(html)


def test_items_to_bring_em_dash_clean(tmp):
    s = _sender_with_db(tmp)
    near = (s._v2_now_local() + timedelta(days=2)).strftime('%Y-%m-%d')
    html = _render(s, items_to_bring=[
        {'item': 'Water bottle — labeled with name', 'date_needed': near,
         'child': 'Jack'}])
    _assert_clean(html)


def test_fold_sublines_em_dash_clean(tmp):
    s = _sender_with_db(tmp)
    near = (s._v2_now_local() + timedelta(days=2)).strftime('%Y-%m-%d')
    html = _render(s, events=[
        {'title': 'Camp Color War', 'date': near, 'child': 'Jack',
         'id': 'ev-1', 'gmail_id': 'gm-1',
         '_sublines': ['Wear blue — team assignments posted',
                       'Bus leaves 8:05 — do not be late']}])
    _assert_clean(html)


def test_kitchen_sink_every_block_at_once_em_dash_clean(tmp):
    """The acceptance bar: em-dashes injected across every suspect surface
    in ONE render come out clean per the gate's em_dash MAJOR check."""
    s = _sender_with_db(tmp)
    today_s = s._v2_now_local().strftime('%Y-%m-%d')
    near = (s._v2_now_local() + timedelta(days=2)).strftime('%Y-%m-%d')
    far = (s._v2_now_local() + timedelta(days=10)).strftime('%Y-%m-%d')
    html = _render(
        s,
        summary='Big week — concerts, forms, and a field trip ahead.',
        schedule_changes=[{'change': 'Recess — moved indoors', 'date': today_s,
                           'child': 'Jack'}],
        events=[
            {'title': 'Art Show — Gallery Night', 'date': near, 'child': 'Jack',
             'description': 'Drop in any time — refreshments served.'},
            {'title': 'Book Fair', 'date': far, 'child': 'Jack',
             'description': 'Cash or card — volunteers needed.'},
        ],
        action_items=[
            {'task': 'Return library books — bin outside the office',
             'deadline': near, 'urgency': 'low', 'child': 'Jack'},
        ],
        items_to_bring=[{'item': 'Sun hat — labeled', 'date_needed': near,
                         'child': 'Jack'}],
    )
    _assert_clean(html)


def test_signed_links_survive_the_chokepoint(tmp):
    """Affordance hrefs (signed tokens, gcal URLs) must be byte-identical
    through the chokepoint — only text nodes are softened."""
    s = _sender_with_db(tmp)
    near = (s._v2_now_local() + timedelta(days=2)).strftime('%Y-%m-%d')
    html = _render(s, events=[
        {'title': 'Science Fair — Setup Day', 'date': near, 'child': 'Jack'}])
    _assert_clean(html)
    assert 'calendar.google.com/calendar/render' in html
    assert '+ Calendar' in html
