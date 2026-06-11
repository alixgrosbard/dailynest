"""General School split into per-school sections (2026-06-05, founder).

A multi-school household (Samantha: Addie @ Ethical Culture Fieldston, Benny @ The
Dalton School) should see TWO General School sections -- one per school -- not one
mixed pile. Single-school households keep the single 'General School' section.
"""
from digest_sender import DigestSender


def _ds(children):
    s = DigestSender.__new__(DigestSender)
    s._gs_children_cache = children
    s._gs_kid_names_cache = {(c['name'].split()[0].lower()) for c in children}
    s._v2_effective_kid = lambda it: (it.get('child') or 'Family')
    s.db = None
    s.user_id = None
    s.base_url = 'https://dailynest.io'
    s._render_variant = 'prod'
    s._cached_user_email = ''
    s._v2_active_section_label = None
    return s


SAM = [{'name': 'Addie', 'school': 'Ethical Culture Fieldston School'},
       {'name': 'Benny', 'school': 'The Dalton School'}]


def test_school_short_label():
    s = _ds(SAM)
    assert s._v2_school_short_label('The Dalton School') == 'Dalton'
    assert s._v2_school_short_label('Ethical Culture Fieldston School') == 'Fieldston'


def test_item_assigned_to_kids_school():
    s = _ds(SAM)
    assert s._v2_general_school_for_item({'title': 'All School Shabbat', 'child': 'Addie'}) \
        == 'Ethical Culture Fieldston School'
    assert s._v2_general_school_for_item({'title': 'Gym Lockers Deadline', 'child': 'Benny'}) \
        == 'The Dalton School'


def test_two_schools_render_two_labeled_sections():
    s = _ds(SAM)
    items = [{'title': 'All School Shabbat Dinner', 'child': 'Addie', 'date': '2026-06-05'},
             {'title': 'Clean Out Gym Lockers Deadline', 'child': 'Benny', 'date': '2026-06-06'}]
    html = s._v2_render_general_school_block(items)
    assert 'Dalton' in html and 'Fieldston' in html       # both school labels
    assert 'Gym Lockers' in html and 'Shabbat' in html
    # the Dalton item appears under the Dalton label, not Fieldston
    d_idx = html.find('Dalton')
    f_idx = html.find('Fieldston')
    gym_idx = html.find('Gym Lockers')
    shab_idx = html.find('Shabbat')
    # each item sits after its own school label
    assert min(d_idx, f_idx) < gym_idx and min(d_idx, f_idx) < shab_idx


def test_dual_attributed_and_family_items_resolve_to_school_no_generic():
    # All-school items are often dual-attributed (a Family copy + a kid copy), and
    # some are Family-only. Neither should produce a third generic section or a
    # cross-section duplicate: dedupe by title (prefer the kid copy) + assign
    # Family items by sender domain seeded from the kid-resolvable items.
    s = _ds(SAM)
    ecfs = 'ECFS <news@ecfs.org>'
    items = [
        # dual-attributed: Family copy + Addie copy of the same event
        {'title': 'Tech Working Group community conversation', 'child': 'Family',
         'date': '2026-06-05', 'source_sender': ecfs},
        {'title': 'Tech Working Group community conversation', 'child': 'Addie',
         'date': '2026-06-05', 'source_sender': ecfs},
        # Family-only ECFS item (no kid copy) -> assigned via sender domain
        {'title': 'All School Shabbat Dinner', 'child': 'Family',
         'date': '2026-06-05', 'source_sender': ecfs},
        # a Dalton kid item
        {'title': 'Gym Lockers Deadline', 'child': 'Benny', 'date': '2026-06-06',
         'source_sender': 'Dalton <news@dalton.org>'},
    ]
    html = s._v2_render_general_school_block(items)
    # exactly two school sections, no generic intro line
    assert 'not tied to one of your kids' not in html
    assert html.count('General School') == 2          # Dalton + Fieldston only
    # the dual-attributed item renders once
    assert html.count('Tech Working Group community conversation') == 1
    assert 'All School Shabbat' in html and 'Gym Lockers' in html


def test_single_school_stays_one_section():
    s = _ds([{'name': 'Benny', 'school': 'The Dalton School'}])
    items = [{'title': 'All School Assembly', 'child': 'Benny', 'date': '2026-06-05'},
             {'title': 'Gym Lockers Deadline', 'child': 'Benny', 'date': '2026-06-06'}]
    html = s._v2_render_general_school_block(items)
    assert 'General School' in html
    # one section: the generic intro line is present (2026-06-11 copy — a
    # self-delimiting sentence so it can't chain onto the label as a run-on)
    assert 'These items are happening at the school' in html
