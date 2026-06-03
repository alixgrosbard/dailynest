"""School-wide closures must NEVER be hidden by the grade-mismatch guard.

Live bug (Hazel, 2026-06-02): "No classes — Clerical Day (3-K, Pre-K,
elementary, middle, K-12, and standalone District 75 programs)" was HIDDEN.
The title lists grade bands that don't exactly match Hazel's grade, so the
grade guard treated it as a mismatch. But a no-classes / closure / holiday day
applies to EVERY kid regardless of grade — parents must always see it.
"""
from grade_utils import apply_grade_mismatch_guard

HAZEL = {'Hazel': '2nd grade'}
CLERICAL = ("No classes — Clerical Day (3-K, Pre-K, elementary, middle, K-12, "
            "and standalone District 75 programs)")


def _guard(title):
    kept, filtered = apply_grade_mismatch_guard(
        [{'title': title, 'child': 'Hazel'}], ['2nd grade'],
        item_kind='event', kid_grades=HAZEL)
    return kept, filtered


def test_clerical_day_no_classes_kept():
    kept, filtered = _guard(CLERICAL)
    assert len(kept) == 1 and not filtered, "a no-classes day must not be hidden"


def test_school_closed_holiday_kept():
    kept, filtered = _guard("School Closed for Thanksgiving Break")
    assert len(kept) == 1 and not filtered


def test_all_divisions_kept():
    kept, filtered = _guard("Picture Retake Day for all divisions")
    assert len(kept) == 1 and not filtered


def test_k12_range_kept():
    kept, filtered = _guard("K-12 Spirit Week kickoff")
    assert len(kept) == 1 and not filtered


def test_snow_day_kept():
    kept, filtered = _guard("Snow Day — all schools closed")
    assert len(kept) == 1 and not filtered


def test_grade_specific_still_filtered():
    # No closure language + a grade that doesn't match Hazel -> still hidden.
    kept, filtered = _guard("5th Grade Band Concert")
    assert not kept and len(filtered) == 1, "grade-specific mismatch still hides"


def test_matching_grade_still_kept():
    kept, filtered = _guard("2nd Grade Field Day")
    assert len(kept) == 1 and not filtered
