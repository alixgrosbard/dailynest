"""Area 1 (2026-06-04): named-kid grade fail-open + integer-grade normalization.

A row attributed to a specific REGISTERED kid must never be silently hidden by
a grade GUESS made against a sibling's grade. And the legacy integer grade
column must normalize correctly ('0' -> kindergarten), so a kindergartner's
events stop getting hidden.
"""

import os
import pytest

from grade_utils import _normalize_grade_token, apply_grade_mismatch_guard


# ---- integer-grade normalization (FIX 1a) ----

def test_integer_zero_is_kindergarten():
    # The bug: '0' used to normalize to '0th grade', so a kindergarten title
    # never matched and got hidden. It must be kindergarten now.
    assert _normalize_grade_token('0') == 'kindergarten'


def test_integer_positive_grades():
    assert _normalize_grade_token('1') == '1st grade'
    assert _normalize_grade_token('7') == '7th grade'
    assert _normalize_grade_token('12') == '12th grade'


def test_negative_grades_stay_none():
    # Deliberate: pre-k(-1)/nursery(-2)/not-yet(-3) return None so the guard
    # stays INERT for pre-school-only families (no new silent-hide surface).
    assert _normalize_grade_token('-1') is None
    assert _normalize_grade_token('-2') is None
    assert _normalize_grade_token('-3') is None


def test_kindergartner_event_kept():
    items = [{'title': 'Kindergarten Celebration', 'child': 'Sam'}]
    kept, filtered = apply_grade_mismatch_guard(
        items, ['0'], item_kind='event', kid_grades={'Sam': '0'})
    assert len(kept) == 1 and not filtered


# ---- named-kid fail-open (FIX 1b) ----

def test_named_kid_blank_grade_failopen():
    # Eddie is registered but his grade is blank/unparseable. A title naming a
    # grade he isn't in must NOT be hidden — it names HIM.
    items = [{'title': '7th Grade Placements', 'child': 'Eddie'}]
    kept, filtered = apply_grade_mismatch_guard(
        items, ['1'], item_kind='event',
        kid_grades={'Jack': '1', 'Eddie': ''})
    assert len(kept) == 1 and not filtered


def test_unregistered_name_no_failopen():
    # Contrast: if the attributed name is NOT a registered kid, no fail-open —
    # it's judged against the union and dropped (proves fail-open keys on the
    # registry, not on any name).
    items = [{'title': '7th Grade Placements', 'child': 'Eddie'}]
    kept, filtered = apply_grade_mismatch_guard(
        items, ['1'], item_kind='event', kid_grades={'Jack': '1'})
    assert not kept and len(filtered) == 1


def test_named_kid_with_grade_still_gates():
    # Regression guard: per-kid gating still works when the grade IS known.
    items = [{'title': '2nd Grade Picnic', 'child': 'Eddie'}]
    kept, filtered = apply_grade_mismatch_guard(
        items, ['7'], item_kind='event', kid_grades={'Eddie': '7'})
    assert not kept and len(filtered) == 1


def test_prek_named_kid_failopen():
    # Pre-K kid (grade -1 -> None) is out of the parseable map but IS a known
    # name -> a row naming them is kept via fail-open.
    items = [{'title': '5th Grade Concert', 'child': 'Tia'}]
    kept, filtered = apply_grade_mismatch_guard(
        items, ['5'], item_kind='event',
        kid_grades={'Tia': '-1', 'Max': '5'})
    assert len(kept) == 1 and not filtered


def test_family_attributed_union_unchanged():
    # Family/unattributed items keep the union behavior (still dropped).
    items = [{'title': '5th Grade Concert', 'child': 'Family'}]
    kept, filtered = apply_grade_mismatch_guard(
        items, ['1'], item_kind='event', kid_grades={'Jack': '1'})
    assert not kept and len(filtered) == 1


def test_failopen_flag_off_disables():
    # The env flag must turn the fail-open OFF without a redeploy.
    items = [{'title': '7th Grade Placements', 'child': 'Eddie'}]
    prev = os.environ.get('GRADE_GUARD_NAMED_FAILOPEN')
    os.environ['GRADE_GUARD_NAMED_FAILOPEN'] = 'off'
    try:
        kept, filtered = apply_grade_mismatch_guard(
            items, ['1'], item_kind='event',
            kid_grades={'Jack': '1', 'Eddie': ''})
        assert not kept and len(filtered) == 1
    finally:
        if prev is None:
            del os.environ['GRADE_GUARD_NAMED_FAILOPEN']
        else:
            os.environ['GRADE_GUARD_NAMED_FAILOPEN'] = prev
