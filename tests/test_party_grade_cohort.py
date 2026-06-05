"""Party-age cohort routing must work for the youngest kids. Spot-check:
allison's "Celina's 4th Birthday Party" should route to Daniel (Pre-K, age ~4),
not Family. Root cause: _grade_to_age_range was string-only and threw on the
integer `grade` column (and misparsed the Pre-K sentinel -1 as grade 1), so a
4-year-old's party never matched the 4-year-old kid whenever current_grade text
was null. Standing bar: promote Family->kid only on a UNIQUE match; else Family.
"""
from attribution_rules import _grade_to_age_range, _infer_party_kid, apply_attribution_rules


def test_grade_range_handles_integer_sentinels():
    assert _grade_to_age_range(-1) == (3, 4)   # Pre-K sentinel
    assert _grade_to_age_range(-2) == (3, 4)   # preschool / nursery / daycare
    assert _grade_to_age_range(0) == (5, 6)    # Kindergarten (falsy int must work)
    assert _grade_to_age_range(1) == (6, 7)    # 1st grade
    assert _grade_to_age_range(-3) is None     # not in school yet -> unknown
    assert _grade_to_age_range(None) == None
    assert _grade_to_age_range('') is None


def test_grade_range_text_path_unchanged():
    assert _grade_to_age_range('1st') == (6, 7)
    assert _grade_to_age_range('Pre-K') == (3, 4)
    assert _grade_to_age_range('kindergarten') == (5, 6)
    assert _grade_to_age_range('nursery') is None  # unchanged: no digit/keyword


def test_celina_party_routes_to_prek_daniel():
    # Exact live shape: current_grade null, grade is the legacy sentinel int.
    kids = [
        {'name': 'Chloe', 'current_grade': None, 'grade': 1},      # 1st -> age ~6-7
        {'name': 'Daniel', 'current_grade': None, 'grade': -1},    # Pre-K -> age ~3-4
    ]
    assert _infer_party_kid("Celina's 4th Birthday Party", kids) == 'Daniel'


def test_kindergartner_party_routes_when_grade_zero():
    kids = [
        {'name': 'Older', 'current_grade': None, 'grade': 3},   # ~8-9
        {'name': 'Kennedy', 'current_grade': None, 'grade': 0},  # K -> ~5-6
    ]
    assert _infer_party_kid("Sam's 6th Birthday", kids) == 'Kennedy'


def test_ambiguous_two_kids_same_age_stays_family():
    kids = [
        {'name': 'TwinA', 'current_grade': None, 'grade': 1},
        {'name': 'TwinB', 'current_grade': None, 'grade': 1},
    ]
    assert _infer_party_kid("Friend's 7th Birthday", kids) is None  # unique-match guard


def test_apply_attribution_promotes_family_party_to_kid():
    kids = [
        {'name': 'Chloe', 'current_grade': None, 'grade': 1},
        {'name': 'Daniel', 'current_grade': None, 'grade': -1},
    ]
    items = [{'title': "Celina's 4th Birthday Party", 'child': 'Family',
              'activity_type': 'kid_party'}]
    # Mutates in place; returns (rerouted_count, marketing_list).
    apply_attribution_rules(items, 'event', None, kids)
    assert items[0]['child'] == 'Daniel'
