"""Age-band veto (camp readiness, 2026-06-27).

The grade-mismatch guard wrongly read AGE bands as grade ranges ("Ages 3-7"
-> grades 3-7), hiding real camp items off in-range kids. Behind the
GRADE_AGE_VETO_ENABLED flag (default OFF), a numeric range that looks like an
age band is NOT expanded into grades, so the item survives. The flag must not
weaken the guard's real job (hiding genuinely out-of-grade items).
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from grade_utils import apply_grade_mismatch_guard, _all_grades_in_title


def _verdict(title, kid_grade):
    kept, filtered = apply_grade_mismatch_guard(
        [{'title': title, 'child': 'Kid'}], [kid_grade],
        item_kind='event', kid_grades={'Kid': kid_grade})
    return 'kept' if (kept and not filtered) else 'filtered'


def test_age_band_kept_when_flag_on(monkeypatch):
    monkeypatch.setenv('GRADE_AGE_VETO_ENABLED', '1')
    assert _verdict('Summer Camp (Ages 3-7)', '2nd grade') == 'kept'


def test_age_band_yrs_suffix_kept_when_flag_on(monkeypatch):
    monkeypatch.setenv('GRADE_AGE_VETO_ENABLED', '1')
    assert _verdict('Soccer Clinic 3-7 yrs', '2nd grade') == 'kept'


def test_real_grade_range_still_kept_for_in_range_kid(monkeypatch):
    monkeypatch.setenv('GRADE_AGE_VETO_ENABLED', '1')
    # K-8 spans 2nd grade; not an age band, so it must still match and be kept.
    assert _verdict('Grades K-8 Assembly', '2nd grade') == 'kept'


def test_explicit_out_of_grade_still_dropped(monkeypatch):
    monkeypatch.setenv('GRADE_AGE_VETO_ENABLED', '1')
    # The veto must not regress the guard's real job.
    assert _verdict('5th Grade Overnight Camp', '1st grade') == 'filtered'


def test_age_band_dropped_when_flag_off(monkeypatch):
    # Documents the bug the flag fixes: OFF = old (wrong) behavior. Uses a
    # kindergartner so the end-of-year rising-grade exception (which would
    # otherwise rescue an in-summer next-grade item) can't mask the bug.
    monkeypatch.delenv('GRADE_AGE_VETO_ENABLED', raising=False)
    assert _verdict('Summer Camp (Ages 3-7)', 'kindergarten') == 'filtered'


def test_age_band_kindergartner_kept_when_flag_on(monkeypatch):
    monkeypatch.setenv('GRADE_AGE_VETO_ENABLED', '1')
    assert _verdict('Summer Camp (Ages 3-7)', 'kindergarten') == 'kept'


def test_helper_age_band_yields_no_grades_when_flag_on(monkeypatch):
    monkeypatch.setenv('GRADE_AGE_VETO_ENABLED', '1')
    assert _all_grades_in_title('Ages 3-7') == []


def test_helper_grade_range_still_expands_when_flag_on(monkeypatch):
    monkeypatch.setenv('GRADE_AGE_VETO_ENABLED', '1')
    grades = set(_all_grades_in_title('Grades K-8 Assembly'))
    assert '2nd grade' in grades and 'kindergarten' in grades
