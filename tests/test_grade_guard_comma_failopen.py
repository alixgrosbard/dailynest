"""CM-4 — grade-guard fail-open for comma multi-kid attribution.

The named-kid fail-open only matched an EXACT single registered name, so a
comma value ('Benjamin,Jonah') fell through and got judged against the
household grade union — hiding a row that names a kid whose OWN grade we can't
parse. Now: a comma value where ANY named part is a registered kid with an
unparseable grade fails open (keeps the row).
"""
import os

from grade_utils import apply_grade_mismatch_guard


def test_comma_both_named_unparseable_grade_failopen():
    # Benjamin + Jonah both registered; Benjamin's grade is unparseable. A title
    # naming a grade out of the union must NOT be hidden — it names them.
    items = [{'title': '7th Grade Placements', 'child': 'Benjamin,Jonah'}]
    kept, filtered = apply_grade_mismatch_guard(
        items, ['1'], item_kind='event',
        kid_grades={'Benjamin': '', 'Jonah': '1'})
    assert len(kept) == 1 and not filtered


def test_comma_one_named_unparseable_grade_failopen():
    # Only one part (Jonah) is a registered kid with unparseable grade; still
    # fails open on the strength of that one.
    items = [{'title': '5th Grade Concert', 'child': 'Benjamin,Jonah'}]
    kept, filtered = apply_grade_mismatch_guard(
        items, ['5'], item_kind='event',
        kid_grades={'Benjamin': '5', 'Jonah': '-1'})
    assert len(kept) == 1 and not filtered


def test_comma_all_unregistered_no_failopen():
    # Neither comma part is a registered kid -> no fail-open, judged against
    # the union and dropped (proves fail-open keys on the registry).
    items = [{'title': '7th Grade Placements', 'child': 'Xander,Yves'}]
    kept, filtered = apply_grade_mismatch_guard(
        items, ['1'], item_kind='event', kid_grades={'Jack': '1'})
    assert not kept and len(filtered) == 1


def test_comma_all_parseable_still_gates_via_union():
    # Every named part has a parseable grade -> falls through to the union
    # (unchanged behavior); a title out of the union is still dropped.
    items = [{'title': '7th Grade Placements', 'child': 'Benjamin,Jonah'}]
    kept, filtered = apply_grade_mismatch_guard(
        items, ['1'], item_kind='event',
        kid_grades={'Benjamin': '1', 'Jonah': '2'})
    assert not kept and len(filtered) == 1


def test_comma_failopen_flag_off_disables():
    items = [{'title': '7th Grade Placements', 'child': 'Benjamin,Jonah'}]
    prev = os.environ.get('GRADE_GUARD_NAMED_FAILOPEN')
    os.environ['GRADE_GUARD_NAMED_FAILOPEN'] = 'off'
    try:
        kept, filtered = apply_grade_mismatch_guard(
            items, ['1'], item_kind='event',
            kid_grades={'Benjamin': '', 'Jonah': '1'})
        assert not kept and len(filtered) == 1
    finally:
        if prev is None:
            del os.environ['GRADE_GUARD_NAMED_FAILOPEN']
        else:
            os.environ['GRADE_GUARD_NAMED_FAILOPEN'] = prev
