"""Phase-in class MEASURABILITY (september_class_audit — defect 3).

Before this change the audit tagged phase_in but scored measurable=0: the
demand pass had no grid/group schema and its flat [:6000] body cut was blind
to PDF-attachment text — so the founder's own phase-in email produced NO
concrete demands and the class looked nonexistent in every scorecard.

Now a phase-in email DEMANDS: per-day items for the FAMILY'S group across the
stated range, no other-group rows, correct times — and one row per day. The
founder's Pre-K specimen is the fixture; the CURRENT production extraction
must grade honestly (measurable, PARTIAL, violations named), an ideal
extraction must grade FULL, and grid-less demands keep the legacy path.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import september_class_audit as sca
from tests.phasein_fixture import (FAMILY_GRID_DATES, MODEL_RESPONSE,
                                   SPECIMEN_DEMANDS, SPECIMEN_EMAIL)


def _extracted(**kw):
    base = {'events': [], 'action_items': [], 'schedule_changes': [],
            'items_to_bring': [], 'kid_profile_signals': []}
    base.update(kw)
    return base


def _production_extraction():
    """What production actually extracted from the specimen on 2026-07-16."""
    return _extracted(events=[dict(e) for e in MODEL_RESPONSE['events']])


def _ideal_extraction():
    """One correct row per family day, right times, no other-group rows."""
    rows = [
        ('2026-09-09', 'Pre-K Orientation for Parents'),
        ('2026-09-10 08:45', 'Pre-K Transition — Group A (8:45–10:00am)'),
        ('2026-09-11 10:30', 'Pre-K Transition — Group A (10:30–11:45am)'),
        ('2026-09-14 08:45', 'Pre-K Transition — Whole Group (8:45–11:00am)'),
        ('2026-09-15 08:45', 'Pre-K Transition — Group A (8:45–12:00pm)'),
        ('2026-09-16 08:45', 'Pre-K Transition — Group A (8:45am–1:00pm, lunch day)'),
        ('2026-09-17 08:45', 'Pre-K Transition — Whole Group (8:45am–1:00pm)'),
        ('2026-09-18 08:45', 'Pre-K Transition — Whole Group (8:45am–1:00pm, lunch for everyone)'),
        ('2026-09-22 08:45', 'Pre-K Regular Schedule Begins (8:45am–2:50pm)'),
    ]
    return _extracted(events=[{'title': t, 'date': d, 'child': 'Lucie'}
                              for d, t in rows])


# ---------------------------------------------------------------------------
# the specimen is MEASURABLE and grades honestly
# ---------------------------------------------------------------------------

def test_specimen_demands_are_measurable():
    r = sca.score_email_class('phase_in', SPECIMEN_DEMANDS,
                              _production_extraction(), captured=True)
    assert r['verdict'] != 'NO_DEMANDS'


def test_specimen_scorecard_measurable_is_positive():
    row = {'id': SPECIMEN_EMAIL['id'], 'subject': SPECIMEN_EMAIL['subject'],
           'sender': SPECIMEN_EMAIL['sender'], 'classes': ['phase_in'],
           'results': {'phase_in': sca.score_email_class(
               'phase_in', SPECIMEN_DEMANDS, _production_extraction(), True)}}
    card = sca.build_scorecard([row])
    assert card['phase_in']['tagged'] == 1
    assert card['phase_in']['measurable'] == 1


def test_current_production_output_grades_partial_with_named_violations():
    """The honest grade of what production stored on 2026-07-16: every family
    day covered, but the Group-B-only row leaked, Sep 10/11 carry duplicate
    rows, and the Sep 18 row lost its 8:45 start."""
    r = sca.score_email_class('phase_in', SPECIMEN_DEMANDS,
                              _production_extraction(), True)
    assert r['verdict'] == 'EXTRACTED_PARTIAL'
    d = r['detail']
    assert d['graded_by'] == 'grid'
    assert d['family_group'] == 'A'
    assert d['dates_demanded'] == FAMILY_GRID_DATES
    assert d['dates_missing'] == []
    assert d['other_group_rows'] == ['Pre-K Transition – Lunch for Group B only']
    assert d['duplicate_days'] == ['2026-09-10', '2026-09-11']
    assert d['time_misses'] == ['2026-09-18 8:45am']


def test_ideal_extraction_grades_full():
    r = sca.score_email_class('phase_in', SPECIMEN_DEMANDS,
                              _ideal_extraction(), True)
    assert r['verdict'] == 'EXTRACTED_FULL', r['detail']


def test_missing_days_grade_partial_and_are_named():
    ex = _ideal_extraction()
    ex['events'] = [e for e in ex['events']
                    if not (e['date'] or '').startswith('2026-09-16')]
    r = sca.score_email_class('phase_in', SPECIMEN_DEMANDS, ex, True)
    assert r['verdict'] == 'EXTRACTED_PARTIAL'
    assert r['detail']['dates_missing'] == ['2026-09-16']


def test_nothing_extracted_grades_none():
    r = sca.score_email_class('phase_in', SPECIMEN_DEMANDS, _extracted(), True)
    assert r['verdict'] == 'EXTRACTED_NONE'


def test_no_family_group_means_no_other_group_concept():
    demands = dict(SPECIMEN_DEMANDS, family_group=None)
    r = sca.score_email_class('phase_in', demands,
                              _production_extraction(), True)
    # Without a stated family group every grid row is relevant and no row can
    # be "another group's" — but the same-day duplicates still show.
    assert r['detail']['other_group_rows'] == []
    assert '2026-09-10' in r['detail']['duplicate_days']


def test_gridless_demands_fall_back_to_the_legacy_path():
    demands = {'phase_in_dates': ['2026-09-03', '2026-09-04'],
               'phase_in_grid': []}
    ev = lambda d: {'title': 'Phase-in', 'date': d}
    r = sca.score_email_class(
        'phase_in', demands,
        _extracted(events=[ev('2026-09-03'), ev('2026-09-04')]), True)
    assert r['verdict'] == 'EXTRACTED_FULL'
    assert 'graded_by' not in r['detail']


# ---------------------------------------------------------------------------
# demand-pass plumbing
# ---------------------------------------------------------------------------

def test_demand_prompt_asks_for_group_and_grid():
    assert 'family_group' in sca._DEMAND_SYSTEM
    assert 'phase_in_grid' in sca._DEMAND_SYSTEM
    assert 'Your child is in GROUP A' in sca._DEMAND_SYSTEM


def test_demand_body_keeps_the_pdf_tail():
    body = ('x' * 7000) + '\n' + sca._PDF_MARKER + '\nGrid: September 10, 8:45am'
    out = sca._demand_body(body)
    assert sca._PDF_MARKER in out
    assert 'September 10' in out
    assert out.startswith('x' * 100)


def test_demand_body_short_and_markerless_bodies_unchanged():
    assert sca._demand_body('short body') == 'short body'
    long_plain = 'y' * 9000
    assert sca._demand_body(long_plain) == 'y' * sca._BODY_HEAD


def test_demand_body_marker_inside_head_not_duplicated():
    body = 'head ' + sca._PDF_MARKER + ' grid text ' + ('z' * 7000)
    out = sca._demand_body(body)
    assert out.count(sca._PDF_MARKER) == 1


def test_time_to_hm():
    assert sca._time_to_hm('8:45am') == '08:45'
    assert sca._time_to_hm(' 08:45') == '08:45'
    assert sca._time_to_hm('1:00pm') == '13:00'
    assert sca._time_to_hm('12:15am') == '00:15'
    assert sca._time_to_hm('9am') == '09:00'
    assert sca._time_to_hm('no clock here') == ''
    assert sca._time_to_hm(None) == ''
