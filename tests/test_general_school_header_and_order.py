"""Fixes 3 + 4 (2026-06-11 QA, karina.rousou) — the General School block.

Fix 3: the section label and its explanatory subtitle read as ONE run-on
string in the shipped digest: "General School Happening at the school, not
tied to one of your kids". The label and explainer were adjacent elements
whose texts chain into a sentence fragment when linearized (text extraction,
forwarding, clients that flatten block elements). The label stays "General
School" in its own eyebrow element; the explainer is its own muted line whose
copy is a self-delimiting sentence ("These items are happening at the
school...") so no rendering collapse can produce the fragment.

Fix 4: rows inside the block sorted by `date or start_time` only — an ACTION
row (which carries `deadline`, not `date`) got an empty sort key, sorted to
the TOP regardless of urgency, and showed NO date at all; meanwhile a
tomorrow-dated item could sit below a Sunday item. Now every row sorts by its
best available date (date / start_time / deadline / date_needed),
chronologically, undated LAST — and deadline-dated rows display their date.
"""

import re

from digest_sender import DigestSender


def _ds(children):
    s = DigestSender.__new__(DigestSender)
    s._gs_kid_names_cache = {(c.get('name') or '').lower() for c in children}
    s._gs_children_cache = children
    s.db = None
    s.user_id = None
    s.base_url = 'https://dailynest.io'
    s._render_variant = 'prod'
    s._cached_user_email = ''
    s._v2_active_section_label = None
    return s


SOLO = [{'name': 'Maria', 'school': 'Heartshare'}]


def _strip_tags(html):
    return re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', ' ', html)).strip()


# ---- fix 3: label + explainer are separate, never the run-on ------------------

def test_label_and_explainer_never_concatenate_into_runon():
    s = _ds(SOLO)
    html = s._v2_render_general_school_block(
        [{'title': 'Annual Fund Gift Deadline', 'child': 'Family',
          'activity_type': 'school', 'date': '2026-07-03'}])
    text = _strip_tags(html)
    assert 'General School Happening at the school' not in text
    assert 'General School Happening' not in text


def test_label_is_alone_in_its_element_and_explainer_is_separate():
    s = _ds(SOLO)
    html = s._v2_render_general_school_block(
        [{'title': 'Annual Fund Gift Deadline', 'child': 'Family',
          'activity_type': 'school', 'date': '2026-07-03'}])
    assert '>General School</div>' in html          # label element, label only
    assert 'not tied to one of your kids' in html   # explainer still present
    # explainer lives in its own element (a muted <p>), not the label element
    m = re.search(r'<p[^>]*>([^<]*not tied to one of your kids[^<]*)</p>', html)
    assert m, 'explainer must be its own element'
    assert 'General School' not in m.group(1)


# ---- fix 4: chronological order, deadline rows dated, undated last ------------

def test_tomorrow_row_sorts_above_sunday_row():
    s = _ds(SOLO)
    items = [
        {'title': 'Sunday Community Picnic', 'child': 'Family',
         'activity_type': 'school', 'date': '2026-06-14'},
        {'title': 'Last Day of Heartshare', 'child': 'Family',
         'activity_type': 'school', 'date': '2026-06-12'},
    ]
    html = s._v2_render_general_school_block(items)
    assert html.index('Last Day of Heartshare') < html.index('Sunday Community Picnic')


def test_deadline_keyed_action_sorts_chronologically_not_first():
    # An action row carries `deadline` (no `date`); it must sort by it, not
    # float to the top on an empty key.
    s = _ds(SOLO)
    items = [
        {'title': 'P+T Survey', 'child': 'Family',
         'activity_type': 'school', 'deadline': '2026-06-14'},
        {'title': 'Last Day of Heartshare', 'child': 'Family',
         'activity_type': 'school', 'date': '2026-06-12'},
    ]
    html = s._v2_render_general_school_block(items)
    assert html.index('Last Day of Heartshare') < html.index('P+T Survey')


def test_deadline_keyed_action_shows_its_date():
    s = _ds(SOLO)
    html = s._v2_render_general_school_block(
        [{'title': 'P+T Survey', 'child': 'Family',
          'activity_type': 'school', 'deadline': '2026-07-03'}])
    assert 'P+T Survey &middot;' in html            # a when actually rendered


def test_undated_row_sorts_last():
    s = _ds(SOLO)
    items = [
        {'title': 'Lost and Found Cleanout', 'child': 'Family',
         'activity_type': 'school'},
        {'title': 'Sunday Community Picnic', 'child': 'Family',
         'activity_type': 'school', 'date': '2026-06-14'},
    ]
    html = s._v2_render_general_school_block(items)
    assert html.index('Sunday Community Picnic') < html.index('Lost and Found Cleanout')
