"""Rising-grade exception must recognize academic-YEAR phrasing.

Live bug (Meg Vlasto, 2026-06-02): "Review Eddie's 7th grade math and language
placements for 2026-2027 ..." was HIDDEN. Eddie is registered 6th grade, so the
grade guard saw "7th grade", called it a mismatch, and hid a clearly-important
item. It's his placement for NEXT year (6th -> 7th, rising). The rising-grade
exception should have kept it, but its language regex matched only
"rising/incoming/next year/entering" -- not a school-year range like "2026-2027".
"""
from grade_utils import _rising_grade_exception, _RISING_RE

EDDIE = "Review Eddie's 7th grade math and language placements for 2026-2027 (Math: 412, Language: Spanish) and contact department chairs if questions"


def test_eddie_placement_kept_via_year_range():
    # 6th-grader, title names 7th (cur+1), June -> rising -> KEEP.
    assert _rising_grade_exception(EDDIE, '', {'6th grade'}, {'7th grade'}, now_month=6) is True


def test_year_range_full_form_matches():
    assert _RISING_RE.search('placements for 2026-2027')


def test_year_range_short_form_matches():
    assert _RISING_RE.search('registration for 2026-27')


def test_year_range_en_dash_matches():
    assert _RISING_RE.search('schedule for 2026–2027')


def test_guard_wrong_grade_not_rising():
    # Year range present, but named grade (5th) is NOT cur+1 of a 6th grader.
    assert _rising_grade_exception('5th grade trip 2026-2027', '', {'6th grade'}, {'5th grade'}, now_month=6) is False


def test_guard_off_season_not_rising():
    # Year range present, but December is outside the May-Aug rising window.
    assert _rising_grade_exception('7th grade placements 2026-2027', '', {'6th grade'}, {'7th grade'}, now_month=12) is False


def test_explicit_rising_language_still_works():
    assert _rising_grade_exception('Welcome rising 7th graders', '', {'6th grade'}, {'7th grade'}, now_month=6) is True
