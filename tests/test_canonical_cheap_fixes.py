"""Canonical cheap fixes (founder-gated), shipped ahead of the durable matcher.

S4: the grade-mismatch guard re-applied to DB-resurfaced Coming Up events.
"""
import main

FOUNDER = "alixgrosbard@gmail.com"
_KIDS_1ST = [{"name": "Jack", "current_grade": "1st"},
             {"name": "Lucie", "current_grade": "nursery"}]


def _events():
    return [
        {"title": "5th Grade Celebration", "start_time": "2026-06-08"},
        {"title": "Family Friday Picnic", "start_time": "2026-06-05"},
    ]


def test_s4_hides_grade_mismatch_for_founder():
    out = main._grade_guard_resurfaced_events(_events(), _KIDS_1ST, FOUNDER)
    titles = [e["title"] for e in out]
    assert "5th Grade Celebration" not in titles   # hidden — no kid in 5th
    assert "Family Friday Picnic" in titles         # kept — no grade named


def test_s4_noop_for_non_allowlisted_user():
    out = main._grade_guard_resurfaced_events(_events(), _KIDS_1ST, "someone-else@x.com")
    assert [e["title"] for e in out] == [e["title"] for e in _events()]  # untouched


def test_s4_noop_when_no_registered_grades():
    kids = [{"name": "Jack"}, {"name": "Lucie"}]   # no grades entered
    out = main._grade_guard_resurfaced_events(_events(), kids, FOUNDER)
    assert len(out) == 2  # can't judge -> keep all


def test_s4_keeps_matching_grade():
    kids = [{"name": "Olen", "current_grade": "5th"}]
    out = main._grade_guard_resurfaced_events(_events(), kids, FOUNDER)
    assert "5th Grade Celebration" in [e["title"] for e in out]  # kid IS in 5th


def test_s4_fail_open_on_bad_input():
    # children is not a list of dicts -> the guard must not raise, returns input
    sentinel = _events()
    out = main._grade_guard_resurfaced_events(sentinel, "not-a-list", FOUNDER)
    assert out is sentinel
