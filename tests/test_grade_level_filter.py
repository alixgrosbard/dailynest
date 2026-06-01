"""Grade-RELEVANCE filter: hide events that clearly belong to a school level
none of the registered kids are in.

Samantha R. / Dalton: the recovered Sunday Blast put "Prom 2026", "Class of
2026 Commencement", "Senior Initiative Presentations" etc. on her 2nd grader
(Benny) — Dalton-wide events that name no explicit grade, so the existing
grade guard (which keys on "Nth grade") missed them. We add a conservative
high-school-level signal: filter HS-only events when no registered kid is in
grades 9-12. Hidden -> recoverable footer, not a silent drop.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from grade_utils import (
    apply_grade_mismatch_guard, title_school_level, _grade_token_level,
)


def _guard(titles, grades):
    items = [{'title': t} for t in titles]
    return apply_grade_mismatch_guard(items, grades, 'event')


def _guard_kid(items, grades, kid_grades, kind='event'):
    return apply_grade_mismatch_guard(items, grades, kind, kid_grades=kid_grades)


# --- Per-kid (school-aware) grade matching ----------------------------------
# Samantha R.: Benny is a 2nd grader at Dalton; Addie is a 1st grader at a
# DIFFERENT school (ECFS). The old guard pooled BOTH kids' grades into one
# union, so a Dalton "1st Grade" event tagged to Benny survived — rescued by
# Addie being in 1st somewhere else. With kid_grades, an item tagged to a
# specific kid is judged against THAT kid's grade only.
_SAM_REG = ['2nd grade', '1st grade']
_SAM_KIDS = {'benny': '2nd grade', 'addie': '1st grade'}


def test_sibling_grade_does_not_rescue_wrong_kid():
    items = [{'title': '1st Grade Half-day Dismissal (FP)', 'child_name': 'Benny'}]
    kept, filt = _guard_kid(items, _SAM_REG, _SAM_KIDS)
    assert [i['title'] for i in filt] == ['1st Grade Half-day Dismissal (FP)']
    assert kept == []
    assert filt[0]['_filter_reason'] == 'grade_mismatch'


def test_union_behavior_without_kid_grades_unchanged():
    # Regression guard: old signature (no kid_grades) keeps union behavior —
    # '1st grade' in the union rescues the item. Must NOT change.
    items = [{'title': '1st Grade Half-day Dismissal (FP)', 'child_name': 'Benny'}]
    kept, filt = apply_grade_mismatch_guard(items, _SAM_REG, 'event')
    assert [i['title'] for i in kept] == ['1st Grade Half-day Dismissal (FP)']
    assert filt == []


def test_correctly_tagged_sibling_kept():
    items = [{'title': '1st Grade Picnic', 'child_name': 'Addie'}]
    kept, filt = _guard_kid(items, _SAM_REG, _SAM_KIDS)
    assert [i['title'] for i in kept] == ['1st Grade Picnic']
    assert filt == []


def test_family_tagged_uses_union():
    items = [{'title': '1st Grade Half-day Dismissal', 'child_name': 'Family'}]
    kept, filt = _guard_kid(items, _SAM_REG, _SAM_KIDS)
    assert [i['title'] for i in kept] == ['1st Grade Half-day Dismissal']
    assert filt == []


def test_unattributed_uses_union():
    items = [{'title': '1st Grade Half-day Dismissal'}]  # no child_name at all
    kept, filt = _guard_kid(items, _SAM_REG, _SAM_KIDS)
    assert [i['title'] for i in kept] == ['1st Grade Half-day Dismissal']
    assert filt == []


def test_unknown_attributed_kid_falls_back_to_union():
    # A kid name with no grade on record -> can't judge per-kid, fall back to
    # the union rather than getting stricter than we can justify.
    items = [{'title': '1st Grade Half-day Dismissal', 'child_name': 'Cousin Mo'}]
    kept, filt = _guard_kid(items, _SAM_REG, _SAM_KIDS)
    assert [i['title'] for i in kept] == ['1st Grade Half-day Dismissal']
    assert filt == []


def test_own_grade_kept_per_kid():
    items = [{'title': 'FP Arch Day - 2nd Grade Dismissal', 'child_name': 'Benny'}]
    kept, filt = _guard_kid(items, _SAM_REG, _SAM_KIDS)
    assert [i['title'] for i in kept] == ['FP Arch Day - 2nd Grade Dismissal']
    assert filt == []


def test_hs_event_filtered_per_kid():
    items = [{'title': 'Prom 2026', 'child_name': 'Benny'}]
    kept, filt = _guard_kid(items, _SAM_REG, _SAM_KIDS)
    assert [i['title'] for i in filt] == ['Prom 2026']


def test_action_kid_field_respected():
    # Actions carry child_name too; per-kid logic must apply with item_kind.
    items = [{'task': 'Bring supplies for 1st Grade art day', 'child_name': 'Benny'}]
    kept, filt = _guard_kid(items, _SAM_REG, _SAM_KIDS, kind='action')
    assert [i['task'] for i in filt] == ['Bring supplies for 1st Grade art day']


def test_prom_filtered_for_lower_grade_family():
    kept, filt = _guard(['Prom 2026'], ['2nd grade'])
    assert [i['title'] for i in filt] == ['Prom 2026']
    assert kept == []
    assert filt[0]['_filter_reason'] == 'grade_mismatch'


def test_commencement_filtered():
    kept, filt = _guard(['Class of 2026 Commencement'], ['2nd grade'])
    assert 'Class of 2026 Commencement' in [i['title'] for i in filt]


def test_senior_filtered_with_lower_and_middle_kids():
    # kindergarten -> lower, 5th -> middle; neither is high school.
    kept, filt = _guard(['Senior Initiative Presentations'], ['kindergarten', '5th grade'])
    assert 'Senior Initiative Presentations' in [i['title'] for i in filt]


def test_hs_event_kept_when_family_has_a_highschooler():
    kept, filt = _guard(['High School Athletics Awards Night'], ['10th grade'])
    assert [i['title'] for i in kept] == ['High School Athletics Awards Night']
    assert filt == []


def test_generic_event_kept():
    kept, filt = _guard(['PA Volunteer Thank You Breakfast on June 2'], ['2nd grade'])
    assert [i['title'] for i in kept] == ['PA Volunteer Thank You Breakfast on June 2']
    assert filt == []


def test_own_grade_event_kept():
    kept, filt = _guard(['FP Arch Day - 2nd Grade Dismissal'], ['2nd grade'])
    assert [i['title'] for i in kept] == ['FP Arch Day - 2nd Grade Dismissal']
    assert filt == []


def test_no_registered_grades_is_noop():
    kept, filt = _guard(['Prom 2026'], [])
    assert [i['title'] for i in kept] == ['Prom 2026']
    assert filt == []


def test_title_school_level():
    assert title_school_level('Prom 2026') == 'high'
    assert title_school_level('Senior Class Trip - Return') == 'high'
    assert title_school_level('High School Athletics Awards') == 'high'
    assert title_school_level('Upper School Open House') == 'high'
    assert title_school_level('Varsity Soccer Finals') == 'high'
    assert title_school_level('College Application Workshop') == 'high'
    assert title_school_level('PA Volunteer Thank You Breakfast') is None
    assert title_school_level('FP Arch Day - 2nd Grade Dismissal') is None


def test_division_abbreviations_and_middle_school():
    # 'HS'/'MS' abbreviations are unambiguous Dalton division markers and
    # were leaking onto a 1st grader. 'Middle School' spelled out now maps to
    # 'middle' (previously deliberately unmatched) — level logic keeps it for
    # a 5th-8th kid and filters it for lower/high families.
    assert title_school_level('HS Report Writing Day') == 'high'
    assert title_school_level('HS Arch Day - Open Lab') == 'high'
    assert title_school_level('MS Students Arrive at School') == 'middle'
    assert title_school_level('MS Arch Day Ceremony') == 'middle'
    assert title_school_level('Middle School Production of As You Like It') == 'middle'
    assert title_school_level('Graduation Rehearsal') == 'high'


def test_abbreviation_false_positive_guard():
    # Case-sensitive abbreviations: the 'Ms.'/'Mr.' honorific and lowercase
    # prose must NOT trip the division filter.
    assert title_school_level("Ms. Robinson's 1st Grade Newsletter") is None
    assert title_school_level('Lost items in the gym') is None  # 'ms' inside 'items'
    assert title_school_level('Hsing family potluck') is None   # 'hs' inside a word


def test_hs_abbrev_event_filtered_for_lower_kid():
    items = [{'title': 'HS Report Writing Day', 'child_name': 'Benny'}]
    kept, filt = _guard_kid(items, _SAM_REG, _SAM_KIDS)
    assert [i['title'] for i in filt] == ['HS Report Writing Day']


def test_ms_abbrev_event_filtered_for_lower_kid():
    items = [{'title': 'MS Arch Day Ceremony', 'child_name': 'Benny'}]
    kept, filt = _guard_kid(items, _SAM_REG, _SAM_KIDS)
    assert [i['title'] for i in filt] == ['MS Arch Day Ceremony']


def test_grade_token_level():
    assert _grade_token_level('2nd grade') == 'lower'
    assert _grade_token_level('4th grade') == 'lower'
    assert _grade_token_level('5th grade') == 'middle'
    assert _grade_token_level('8th grade') == 'middle'
    assert _grade_token_level('9th grade') == 'high'
    assert _grade_token_level('12th grade') == 'high'
    assert _grade_token_level('kindergarten') == 'lower'
    assert _grade_token_level('pre-k') == 'lower'
