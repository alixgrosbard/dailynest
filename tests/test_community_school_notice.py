"""Area 2 (2026-06-04): PA-prefix community demote (high-precision, env-gated)
+ items_to_bring field-bug fix."""

import os
import pytest

from attribution_rules import (
    is_community_school_notice, _PA_PREFIX, apply_attribution_rules,
)

KIDS = [{'name': 'Benny', 'current_grade': '2nd grade', 'school': 'Dalton'}]


# ---- is_community_school_notice ----

def test_pa_prefix_demotes():
    assert is_community_school_notice('Spring Gala', 'PA: Spring Gala', KIDS) is True
    assert is_community_school_notice('', 'PTA: Annual Auction', KIDS) is True


def test_no_pa_prefix_not_demoted_here():
    # Night Market / Showcase with NO PA prefix are NOT demoted at attribution
    # time (handled at render in the General School section).
    assert is_community_school_notice('Asian Night Market', 'Asian Night Market', KIDS) is False
    assert is_community_school_notice('Spring Showcase', 'Spring Showcase', KIDS) is False


def test_kid_named_kept():
    assert is_community_school_notice(
        "Benny's Dance Showcase", "PA: Benny's Dance Showcase", KIDS) is False


def test_grade_match_kept():
    kids5 = [{'name': 'Mia', 'current_grade': '5th'}]
    assert is_community_school_notice('5th Grade Concert', 'PA: 5th Grade Concert', kids5) is False


def test_grade_range_kept():
    # range-aware: a registered 3rd grader is inside K-5 -> kept.
    kids3 = [{'name': 'Sam', 'current_grade': '3rd grade'}]
    assert is_community_school_notice(
        'Grades K-5 Science Fair', 'PA: Grades K-5 Science Fair', kids3) is False


def test_reads_subject_full_when_title_generic():
    assert is_community_school_notice('Reminder', 'PA: Spring Gala', KIDS) is True


def test_pa_prefix_precision():
    for good in ('PA: Gala', 'PTA: Auction', 'PTO - Meeting', 'Parents Association: Update'):
        assert _PA_PREFIX.match(good), good
    for bad in ('PA system testing', 'Papa Johns order', 'PARCC testing',
                'Parental controls', 'Spring PA: gala'):
        assert not _PA_PREFIX.match(bad), bad


# ---- end-to-end through apply_attribution_rules (env-gated) ----

def _set_flag(on):
    if on:
        os.environ['COMMUNITY_SCHOOL_DEMOTE'] = '1'
    else:
        os.environ.pop('COMMUNITY_SCHOOL_DEMOTE', None)


def test_demote_overrides_single_kid_keep_when_enabled():
    _set_flag(True)
    try:
        items = [{'title': 'Spring Gala', 'source_subject_full': 'PA: Spring Gala',
                  'child': 'Benny'}]
        apply_attribution_rules(items, 'event', sender_lookup=lambda it: None,
                                children_list=KIDS, single_kid_school_keep=True)
        assert items[0]['child'] == 'Family'
        assert items[0]['_routing_source'] == 'community_school_notice'
    finally:
        _set_flag(False)


def test_no_demote_when_flag_off():
    _set_flag(False)
    items = [{'title': 'Spring Gala', 'source_subject_full': 'PA: Spring Gala',
              'child': 'Benny'}]
    apply_attribution_rules(items, 'event', sender_lookup=lambda it: None,
                            children_list=KIDS, single_kid_school_keep=True)
    assert items[0]['child'] == 'Benny'  # gated off -> unchanged


def test_items_to_bring_reads_item_field():
    # The brings bug: apply_attribution_rules used to read 'task' (empty on
    # brings). With item_kind='bring' it reads 'item'.
    _set_flag(True)
    try:
        items = [{'item': 'Spring Gala', 'source_subject_full': 'PA: Spring Gala',
                  'child': 'Benny'}]
        apply_attribution_rules(items, 'bring', sender_lookup=lambda it: None,
                                children_list=KIDS, single_kid_school_keep=True)
        assert items[0]['child'] == 'Family'
    finally:
        _set_flag(False)
