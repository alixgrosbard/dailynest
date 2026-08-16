"""'Look around' attribution for early-childhood content. Spot-check: jpkafenbaum's
"Moving Up Day (Red Room)" was tagged Mason (Kindergarten, PS 267) when the
color-room / nursery context obviously belongs to Julian (Central Synagogue
Nursery). Safe by construction: only fires when the family has EXACTLY ONE
nursery/preschool kid, so it can never pick a wrong sibling."""
from attribution_rules import route_early_childhood


JPK_KIDS = [
    {'name': 'Julian', 'grade': -2, 'current_grade': 'nursery',
     'school': 'Central Synagogue Nursery School'},
    {'name': 'Mason', 'grade': 0, 'current_grade': 'kindergarten',
     'school': 'East Side Elementary School (PS 267)'},
    {'name': 'Spencer', 'grade': -3, 'current_grade': None, 'school': None},
]


def _route(items, kids=JPK_KIDS):
    route_early_childhood(items, kids, item_kind='event')
    return items


def test_color_room_routes_to_unique_nursery_kid_over_wrong_sibling():
    items = [{'title': 'Moving Up Day (Red Room)', 'child': 'Mason',
              'source_subject': '5/28 Gold Room Weekly Newsletter'}]
    assert _route(items)[0]['child'] == 'Julian'


def test_promotes_family_nursery_item():
    items = [{'title': 'Moving Up Day Dinner for Silver & Red Rooms', 'child': 'Family',
              'source_subject': 'Gold Room Weekly Newsletter'}]
    assert _route(items)[0]['child'] == 'Julian'


def test_nursery_keyword_in_subject_routes():
    items = [{'title': 'Pajama Day', 'child': 'Family',
              'source_subject': 'Nursery School Weekly Update'}]
    assert _route(items)[0]['child'] == 'Julian'


def test_non_early_item_untouched():
    items = [{'title': 'New Parent Happy Hour', 'child': 'Family',
              'source_subject': 'Gold Room Weekly Newsletter'}]
    assert _route(items)[0]['child'] == 'Family'


def test_school_age_item_never_grabbed_by_nursery_kid():
    items = [{'title': 'Grades K-1 Musical Theater', 'child': 'Mason',
              'source_subject': 'PS267 Culminating Events'}]
    assert _route(items)[0]['child'] == 'Mason'  # no early signal -> unchanged


def test_two_nursery_kids_stays_ambiguous():
    twins = [
        {'name': 'A', 'grade': -2, 'current_grade': 'nursery'},
        {'name': 'B', 'grade': -1, 'current_grade': 'pre-k'},
    ]
    items = [{'title': 'Moving Up Day (Red Room)', 'child': 'Family', 'source_subject': ''}]
    route_early_childhood(items, twins, item_kind='event')
    assert items[0]['child'] == 'Family'  # 2 early kids -> can't disambiguate


def test_no_nursery_kid_no_op():
    older = [{'name': 'Solo', 'grade': 3, 'current_grade': '3rd'}]
    items = [{'title': 'Red Room Party', 'child': 'Family', 'source_subject': ''}]
    route_early_childhood(items, older, item_kind='event')
    assert items[0]['child'] == 'Family'


# --- adversarial-verifier regression cases ---------------------------------

def test_writes_both_child_keys_so_reroute_survives_save():
    # Parser items carry BOTH 'child' and 'child_name'; persistence reads
    # 'child'. The reroute must update both, not just one.
    items = [{'title': 'Moving Up Day (Red Room)', 'child': 'Mason',
              'child_name': 'Mason', 'source_subject': 'Gold Room Newsletter'}]
    route_early_childhood(items, JPK_KIDS, item_kind='event')
    assert items[0]['child'] == 'Julian'
    assert items[0]['child_name'] == 'Julian'


def test_all_school_grade_spanning_not_grabbed():
    for title, subj in [
        ('Pre-K through 5th Grade Field Day', ''),
        ('Welcome to Kindergarten Tour', 'For rising pre-k families'),
        ('Star Room Coding Club grades 3-5', ''),
        ('Annual Book Fair', 'Pre-K and Elementary News'),
    ]:
        items = [{'title': title, 'child': 'Family', 'child_name': 'Family',
                  'source_subject': subj}]
        route_early_childhood(items, JPK_KIDS, item_kind='event')
        assert items[0]['child'] == 'Family', f'{title!r} must stay Family'


def test_theater_and_adult_color_room_not_grabbed():
    for title in ('Spring Concert in the Green Room', 'Sun Room Yoga (adults)',
                  'Silver Room Performance Night'):
        items = [{'title': title, 'child': 'Mason', 'child_name': 'Mason',
                  'source_subject': ''}]
        route_early_childhood(items, JPK_KIDS, item_kind='event')
        assert items[0]['child'] == 'Mason', f'{title!r} must not reroute'


def test_subject_masthead_does_not_override_confident_sibling():
    # A nursery keyword ONLY in the subject must not flip a sibling's confident tag.
    items = [{'title': 'Annual Book Fair', 'child': 'Mason', 'child_name': 'Mason',
              'source_subject': 'Nursery School Weekly Update'}]
    route_early_childhood(items, JPK_KIDS, item_kind='event')
    assert items[0]['child'] == 'Mason'


def test_subject_masthead_still_promotes_family():
    items = [{'title': 'Pajama Day', 'child': 'Family', 'child_name': 'Family',
              'source_subject': 'Nursery School Weekly Update'}]
    route_early_childhood(items, JPK_KIDS, item_kind='event')
    assert items[0]['child'] == 'Julian'


def test_3k_keyword_routes_off_baby_onto_unique_nursery_kid():
    items = [{'title': "Complete Spencer's 3K registration packet",
              'child': 'Spencer', 'child_name': 'Spencer',
              'source_subject': 'East 57th 3K Acceptance'}]
    route_early_childhood(items, JPK_KIDS, item_kind='event')
    assert items[0]['child'] == 'Julian'
    assert items[0]['child_name'] == 'Julian'


def test_3k_keyword_with_live_julian_prek_grade():
    live = [
        {'name': 'Julian', 'grade': -1, 'current_grade': 'pre-k',
         'school': 'Central Synagogue Nursery School'},
        {'name': 'Mason', 'grade': 1, 'current_grade': '1st',
         'school': 'East Side Elementary School (PS 267)'},
        {'name': 'Spencer', 'grade': -3, 'current_grade': None, 'school': None},
    ]
    items = [{'title': "Complete Spencer's 3K registration packet",
              'child': 'Spencer', 'source_subject': 'East 57th 3K Acceptance'}]
    route_early_childhood(items, live, item_kind='event')
    assert items[0]['child'] == 'Julian'
