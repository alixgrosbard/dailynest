"""Grade RANGES that cover a kid's grade must match (not hide).

Root cause behind Hazel's Clerical Day (founder: "it says prek/K-12... which
lists ALL grades"): the matcher extracted endpoint tokens but didn't understand
"K-12" / "K-5" / "1st-3rd" / "6-8" as a RANGE that covers a kid whose grade
falls between the endpoints. So a 2nd-grader's "Grades K-5 Art Show" got hidden.
"""
from grade_utils import apply_grade_mismatch_guard


def _g(title, kid_grade):
    kept, filtered = apply_grade_mismatch_guard(
        [{'title': title, 'child': 'Kid'}], [kid_grade],
        item_kind='event', kid_grades={'Kid': kid_grade})
    return 'kept' if (kept and not filtered) else 'filtered'


def test_k5_covers_2nd():
    assert _g("Grades K-5 Art Show", '2nd grade') == 'kept'


def test_k5_excludes_7th():
    assert _g("Grades K-5 Art Show", '7th grade') == 'filtered'


def test_1_3_covers_2nd():
    assert _g("1st-3rd Grade Picnic", '2nd grade') == 'kept'


def test_6_8_excludes_2nd():
    assert _g("Grades 6-8 Spring Dance", '2nd grade') == 'filtered'


def test_6_8_covers_7th():
    assert _g("Grades 6-8 Spring Dance", '7th grade') == 'kept'


def test_grades_2_to_4_covers_3rd():
    assert _g("Grades 2 to 4 swim unit", '3rd grade') == 'kept'


def test_single_grade_still_filters():
    # Unchanged behavior: a single off-grade item still hides.
    assert _g("5th Grade Band Concert", '1st grade') == 'filtered'


def test_single_matching_grade_kept():
    assert _g("2nd Grade Field Day", '2nd grade') == 'kept'
