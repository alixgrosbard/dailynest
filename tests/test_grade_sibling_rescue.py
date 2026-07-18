"""Sibling-grade rescue (2026-07-18, Lucie pre-K incident).

Anchor: ECFS sent "Pre-K Group A Transition 2026 Schedule" (Lucie starts
pre-K in the fall). The shared-school override attributed every phase-in
event to 1st-grader Jack; the grade-mismatch guard then saw "Pre-K" != Jack's
grade and HID the entire schedule — the exact class this product exists to
prevent. The rescue: when the title's grade misses the attributed kid but IS
a registered sibling's grade, reattribute to that sibling and keep.

Lucie was doubly invisible because pre-K registrations from the legacy
integer column store grade=-1, which _normalize_grade_token deliberately
returns None for (so the guard never ACTIVATES for pre-school-only
families). The rescue uses its own normalizer that parses -1/-2 for
MATCHING only — guard activation is unchanged.
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from grade_utils import (
    apply_grade_mismatch_guard,
    _normalize_grade_token,
    _normalize_grade_token_rescue,
)


def _ev(title, child='Jack'):
    return {'title': title, 'child_name': child}


# ------------------------------------------------------------- the anchor case

def test_prek_transition_reattributed_to_prek_sibling_not_hidden():
    """Jack (1st grade) + Lucie (pre-K, legacy int -1): every 'Pre-K
    Transition' event attributed to Jack must be KEPT and reattributed to
    Lucie — never hidden."""
    items = [
        _ev('Pre-K Transition — Group A (8:45–10:00am)'),
        _ev('Pre-K Transition — Whole Group (8:45am–1:00pm, lunch for all)'),
        _ev('Pre-K Orientation for Parents'),
        _ev('Pre-K Regular Schedule Begins (8:45am–2:50pm)'),
    ]
    kept, filtered = apply_grade_mismatch_guard(
        items, ['1st grade', '-1'], item_kind='event',
        kid_grades={'Jack': '1st grade', 'Lucie': '-1'})
    assert filtered == []
    assert len(kept) == 4
    for it in kept:
        assert it['child_name'] == 'Lucie'
        assert it['_routing_source'] == 'grade_sibling_rescue'


def test_prek_text_grade_also_rescues():
    """Same rescue when the sibling's grade is stored as TEXT ('Pre-K')."""
    kept, filtered = apply_grade_mismatch_guard(
        [_ev('Pre-K Transition — Group A (10:30–11:45am)')],
        ['1st grade', 'Pre-K'], item_kind='event',
        kid_grades={'Jack': '1st grade', 'Lucie': 'Pre-K'})
    assert filtered == []
    assert kept[0]['child_name'] == 'Lucie'


def test_rescue_applies_to_actions_too():
    kept, filtered = apply_grade_mismatch_guard(
        [{'task': 'Return the Pre-K health form', 'child_name': 'Jack'}],
        ['1st grade', '-1'], item_kind='action',
        kid_grades={'Jack': '1st grade', 'Lucie': '-1'})
    assert filtered == []
    assert kept[0]['child_name'] == 'Lucie'


# --------------------------------------------------------------- non-rescue

def test_no_matching_sibling_still_hides():
    """'5th Grade Celebration' with no 5th-grade kid registered: the original
    B-9 behavior is unchanged — hidden."""
    kept, filtered = apply_grade_mismatch_guard(
        [_ev('5th Grade Celebration')],
        ['1st grade', '-1'], item_kind='event',
        kid_grades={'Jack': '1st grade', 'Lucie': '-1'})
    assert kept == []
    assert len(filtered) == 1
    assert filtered[0]['_filter_reason'] == 'grade_mismatch'


def test_matching_kid_already_attributed_keeps_without_rescue():
    """When the attributed kid's own grade matches, the existing keep fires
    and attribution is untouched."""
    kept, filtered = apply_grade_mismatch_guard(
        [_ev('1st Grade Field Day', child='Jack')],
        ['1st grade', '-1'], item_kind='event',
        kid_grades={'Jack': '1st grade', 'Lucie': '-1'})
    assert filtered == []
    assert kept[0]['child_name'] == 'Jack'
    assert '_routing_source' not in kept[0]


def test_kill_switch_restores_old_behavior(monkeypatch):
    monkeypatch.setenv('GRADE_SIBLING_RESCUE_ENABLED', '0')
    kept, filtered = apply_grade_mismatch_guard(
        [_ev('Pre-K Transition — Group A (8:45–10:00am)')],
        ['1st grade', '-1'], item_kind='event',
        kid_grades={'Jack': '1st grade', 'Lucie': '-1'})
    assert kept == []
    assert len(filtered) == 1


def test_two_matching_siblings_get_comma_attribution():
    kept, filtered = apply_grade_mismatch_guard(
        [_ev('Kindergarten Welcome Picnic', child='Jack')],
        ['4th grade', 'kindergarten', 'K'], item_kind='event',
        kid_grades={'Jack': '4th grade', 'Mia': 'kindergarten', 'Zoe': 'K'})
    assert filtered == []
    assert kept[0]['child_name'] == 'Mia,Zoe'


# ------------------------------------------- school boundary (Samantha anchor)

def test_digit_grade_never_hops_schools():
    """The Samantha R. anchor stands: a Dalton '1st Grade' notice tagged to
    2nd-grader Benny must stay HIDDEN — 1st-grader Addie is at ECFS, a
    different school, so no rescue."""
    kept, filtered = apply_grade_mismatch_guard(
        [_ev('1st Grade Half-day Dismissal (FP)', child='Benny')],
        ['2nd grade', '1st grade'], item_kind='event',
        kid_grades={'Benny': '2nd grade', 'Addie': '1st grade'},
        kid_schools={'Benny': 'Dalton', 'Addie': 'ECFS'})
    assert kept == []
    assert len(filtered) == 1


def test_digit_grade_rescues_with_same_school_proof():
    """Same-school siblings: a '3rd Grade Concert' tagged to the 5th grader
    is the 3rd-grade sibling's event — reattribute, don't hide."""
    kept, filtered = apply_grade_mismatch_guard(
        [_ev('3rd Grade Concert', child='Max')],
        ['5th grade', '3rd grade'], item_kind='event',
        kid_grades={'Max': '5th grade', 'Nina': '3rd grade'},
        kid_schools={'Max': 'ECFS', 'Nina': 'ECFS'})
    assert filtered == []
    assert kept[0]['child_name'] == 'Nina'


def test_digit_grade_no_school_data_stays_hidden():
    """Without school data there's no same-school proof — digit grades keep
    the old hide behavior (fail toward the recoverable footer, not a guess)."""
    kept, filtered = apply_grade_mismatch_guard(
        [_ev('1st Grade Art Show', child='Benny')],
        ['2nd grade', '1st grade'], item_kind='event',
        kid_grades={'Benny': '2nd grade', 'Addie': '1st grade'})
    assert kept == []
    assert len(filtered) == 1


# ------------------------------------------------- rescue normalizer contract

def test_rescue_normalizer_parses_negative_ints_main_stays_none():
    """The deliberate None for -1/-2 in the MAIN normalizer must not change
    (it keeps the guard from activating for pre-school-only families); the
    rescue variant parses them."""
    assert _normalize_grade_token('-1') is None
    assert _normalize_grade_token('-2') is None
    assert _normalize_grade_token_rescue('-1') == 'pre-k'
    assert _normalize_grade_token_rescue('-2') == 'nursery'
    assert _normalize_grade_token_rescue('1st grade') == '1st grade'
    assert _normalize_grade_token_rescue('-3') is None


def test_guard_still_inactive_for_preschool_only_family():
    """A family whose ONLY kid is pre-K (grade -1): registered set normalizes
    empty, guard stays a no-op — nothing hidden, nothing rescued."""
    items = [_ev('5th Grade Celebration', child='Lucie')]
    kept, filtered = apply_grade_mismatch_guard(
        items, ['-1'], item_kind='event', kid_grades={'Lucie': '-1'})
    assert filtered == []
    assert kept == items
