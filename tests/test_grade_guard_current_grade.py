"""Regression test for the grade-mismatch guard reading textual grades
(2026-05-30). The Settings UI writes current_grade as text ("1st", "nursery");
the guard must filter an event naming a different grade. Bug: the guard had
been reading the empty `grade` INTEGER column, so it stayed inert and
"5th Grade Celebration" reached a 1st-grade/nursery parent.
"""
from grade_utils import apply_grade_mismatch_guard


def test_textual_grades_filter_mismatched_event():
    items = [
        {"title": "5th Grade Celebration"},   # names 5th -> mismatch
        {"title": "1st Grade Picnic"},        # matches Jack (1st)
        {"title": "Pajama Day"},              # no grade named -> always kept
    ]
    kept, filtered = apply_grade_mismatch_guard(items, ["1st", "nursery"], item_kind="event")
    kept_titles = {i["title"] for i in kept}
    filtered_titles = {i["title"] for i in filtered}
    assert "5th Grade Celebration" in filtered_titles
    assert "1st Grade Picnic" in kept_titles
    assert "Pajama Day" in kept_titles
    assert filtered[0]["_filter_reason"] == "grade_mismatch"


def test_nursery_kid_does_not_match_grade_events():
    items = [{"title": "5th Grade Field Trip"}]
    kept, filtered = apply_grade_mismatch_guard(items, ["nursery"], item_kind="event")
    assert kept == [] and len(filtered) == 1


def test_no_registered_grades_is_noop():
    items = [{"title": "5th Grade Celebration"}]
    kept, filtered = apply_grade_mismatch_guard(items, [], item_kind="event")
    assert kept == items and filtered == []
