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
    # deliberately NOT matched (5th-grade boundary varies; explicit grades handled elsewhere)
    assert title_school_level('Middle School Production of As You Like It') is None
    assert title_school_level('FP Arch Day - 2nd Grade Dismissal') is None


def test_grade_token_level():
    assert _grade_token_level('2nd grade') == 'lower'
    assert _grade_token_level('4th grade') == 'lower'
    assert _grade_token_level('5th grade') == 'middle'
    assert _grade_token_level('8th grade') == 'middle'
    assert _grade_token_level('9th grade') == 'high'
    assert _grade_token_level('12th grade') == 'high'
    assert _grade_token_level('kindergarten') == 'lower'
    assert _grade_token_level('pre-k') == 'lower'
