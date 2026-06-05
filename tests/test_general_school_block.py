"""Area 5 (2026-06-04): visible "General School" section — detection,
partition, render. Detection grabs school-wide items naming no specific kid
(Family-tagged, or all-school tagged to the SOLE enrollee), and crucially LEAVES
a kid item on the kid when a same-school sibling exists (critic guardrail)."""

from digest_sender import DigestSender


def _ds(kid_names, children):
    s = DigestSender.__new__(DigestSender)
    s._gs_kid_names_cache = set(kid_names)
    s._gs_children_cache = children
    # Minimal attrs the event-row renderer reads on a bare instance.
    s.db = None
    s.user_id = None
    s.base_url = 'https://dailynest.io'
    s._render_variant = 'prod'
    s._cached_user_email = ''
    s._v2_active_section_label = None
    return s


SOLO = [{'name': 'Benny', 'school': 'Dalton'}]
TWO_SAME = [{'name': 'Lucie', 'school': 'ECFS'}, {'name': 'Jack', 'school': 'ECFS'}]


def _ev(title, child='Family', at='school', date='2026-06-20'):
    return {'title': title, 'child': child, 'activity_type': at, 'date': date}


# ---- detection ----

def test_grabs_family_tagged_school_item():
    s = _ds({'benny'}, SOLO)
    assert s._v2_is_general_school(_ev('Annual Fund Gift Deadline', child='Family'))


def test_grabs_allschool_on_sole_enrollee():
    s = _ds({'benny'}, SOLO)
    assert s._v2_is_general_school(_ev('Open House', child='Benny'))


def test_leaves_kid_item_when_sibling_same_school():
    # Critic guardrail: 'Open House' tagged Lucie in a 2-kids-same-school
    # household must STAY on Lucie (Lucie is not the sole enrollee).
    s = _ds({'lucie', 'jack'}, TWO_SAME)
    assert not s._v2_is_general_school(_ev('Open House', child='Lucie'))


def test_does_not_grab_grade_specific():
    s = _ds({'benny'}, SOLO)
    assert not s._v2_is_general_school(_ev('1st Grade Half-day Dismissal', child='Benny'))


def test_does_not_grab_alert():
    s = _ds({'benny'}, SOLO)
    assert not s._v2_is_general_school(_ev('School Closure - Snow Day', child='Family'))


def test_does_not_grab_kid_named_in_title():
    s = _ds({'benny'}, SOLO)
    assert not s._v2_is_general_school(_ev("Benny's Spring Concert", child='Benny'))


def test_substring_name_near_miss_still_grabs():
    # word-boundary: 'ben' must not match 'Bennett'
    s = _ds({'ben'}, [{'name': 'Ben', 'school': 'Dalton'}])
    assert s._v2_is_general_school(_ev('Bennett Hall Open House', child='Family'))


def test_grabs_allschool_even_when_religious_or_camp_tagged():
    # 2026-06-05 (founder): an ALL-SCHOOL / school-community event is school-wide
    # regardless of the (corrupt) activity_type tag. Live: 'All School Shabbat
    # Dinner' was stored 'religious'/'camp'; 'Community Conversation about AI' was
    # stored 'camp'. All belong in the compact General School section.
    s = _ds({'benny'}, SOLO)
    assert s._v2_is_general_school(_ev('All School Shabbat Dinner', child='Family', at='religious'))
    assert s._v2_is_general_school(_ev('Community Conversation about AI', child='Family', at='camp'))


def test_does_not_grab_non_schoolwide_family_item():
    # a Family item with NO school-wide signal stays a normal row (not collapsed)
    s = _ds({'benny'}, SOLO)
    assert not s._v2_is_general_school(_ev('Dentist appointment', child='Family', at='other'))


def test_does_not_grab_family_friday_class_event():
    # "Family Friday" is a kid-participation class event (you attend with your
    # child) — must NOT land in General School even when mis-tagged Family.
    s = _ds({'jack'}, [{'name': 'Jack', 'school': 'ECFS'}])
    assert not s._v2_is_general_school(_ev(
        'Family Friday - Publishing Party and Inclusive Playground Share', child='Family'))
    assert not s._v2_is_general_school(_ev('Family Night Celebration', child='Family'))
    # but a genuine whole-school item with 'family' NOT as the series prefix is fine
    assert s._v2_is_general_school(_ev('Annual Fund Gift Deadline', child='Family'))


# ---- partition (fail-open) ----

def test_partition_pulls_only_general():
    s = _ds({'benny'}, SOLO)
    tw = [_ev('Annual Fund Gift Deadline', child='Family'),
          _ev('1st Grade Picnic', child='Benny')]
    cleaned_tw, general = s._v2_partition_general_school(tw)
    assert len(general) == 1 and general[0]['title'] == 'Annual Fund Gift Deadline'
    assert len(cleaned_tw) == 1 and cleaned_tw[0]['title'] == '1st Grade Picnic'


def test_partition_empty_leaves_lists_untouched():
    s = _ds({'benny'}, SOLO)
    tw = [_ev('1st Grade Picnic', child='Benny')]
    cleaned_tw, general = s._v2_partition_general_school(tw)
    assert general == [] and cleaned_tw == tw


def test_partition_covers_today_lists_too():
    # 2026-06-05: TODAY's school-wide items collapse too, but a today kid-item and
    # a today SAFETY alert stay full Today rows. Mirrors the live call that now
    # passes today_actions/today_events through the partition.
    s = _ds({'benny'}, SOLO)
    today_a = [{'title': 'P+T Survey deadline', 'child': 'Family',
                'activity_type': 'school', 'deadline': '2026-06-05'}]
    today_e = [_ev('All School Shabbat Dinner', child='Family', at='religious', date='2026-06-05'),
               _ev('Early Dismissal at noon', child='Family', at='school', date='2026-06-05'),
               _ev("Benny's Spring Concert", child='Benny', date='2026-06-05')]
    this_week = [_ev('Annual Fund Gift Deadline', child='Family')]
    c_ta, c_te, c_tw, general = s._v2_partition_general_school(today_a, today_e, this_week)
    titles = {g['title'] for g in general}
    assert titles == {'P+T Survey deadline', 'All School Shabbat Dinner', 'Annual Fund Gift Deadline'}
    assert c_ta == []                                  # P+T pulled from today actions
    kept_today = {e['title'] for e in c_te}
    assert kept_today == {'Early Dismissal at noon', "Benny's Spring Concert"}  # alert + kid stay


# ---- render ----

def test_render_compact_small_font_no_mutation():
    # 2026-06-05: compact small-font one-liners (not full cards), to shrink the
    # digest. Read-only.
    s = _ds({'benny'}, SOLO)
    src = _ev('Open House', child='Benny', date='2026-06-20')
    html = s._v2_render_general_school_block([src])
    assert 'General School' in html       # eyebrow
    assert 'Open House' in html           # title present
    assert 'font-size:13px' in html       # compact small-font line
    assert '<table' not in html           # NOT full event-row cards
    assert src['child'] == 'Benny'        # source dict NOT mutated


def test_render_empty_state():
    s = _ds({'benny'}, SOLO)
    assert s._v2_render_general_school_block([]) == ''
