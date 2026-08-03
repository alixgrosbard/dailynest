"""FIX 2 — the grade-mismatch guard ABSTAINS when a kid's grade is stale AND
unconfirmed (GRADE_STALENESS_ABSTAIN, default OFF).

Measured 2026-08-03, three-way replay of the same 107 hidden rows through the
real guard with real child records:
    stale grades as stored -> 94 stay hidden
    stale + 1 bump         -> 80 stay hidden (rescues 14, NEWLY hides 7)
    abstain                ->  0 stay hidden (rescues all 107)
Abstain strictly dominates. The 7 bump-casualties concentrate on the Pre-K/K
cohort, where a repeated year is most common.

The scope rule: hiding requires CURRENT evidence about exactly the kid the item
is about. One registered kid, grade confirmed by the parent this school year ->
full strength. Anything else -> keep.

NOT premised on "a higher grade is more exclusionary" — that hypothesis was
measured and REFUTED (`_all_grades_in_title("Grades 3-8")` expands to the whole
set and matching is a set intersection).
"""
import os
import sys
from datetime import datetime, timedelta

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import grade_utils
from grade_utils import (apply_grade_mismatch_guard, school_year_start,
                         stale_unconfirmed_kid_names)

import pytest


NOW = datetime.now()
YEAR_START = school_year_start(NOW)
# A stamp inside the current school year (confirmed/fresh) and one before it.
FRESH = (YEAR_START + timedelta(days=1)).strftime('%Y-%m-%d %H:%M:%S')
STALE = (YEAR_START - timedelta(days=30)).strftime('%Y-%m-%d %H:%M:%S')


def _on(monkeypatch):
    monkeypatch.setenv('GRADE_STALENESS_ABSTAIN', '1')


def _off(monkeypatch):
    monkeypatch.delenv('GRADE_STALENESS_ABSTAIN', raising=False)


def _kid(name, grade, confirmed=None, advanced=None, created=STALE):
    return {'name': name, 'current_grade': grade, 'created_at': created,
            'grade_confirmed_at': confirmed, 'grade_advanced_at': advanced}


def _run(items, children, item_kind='event'):
    grades = [c['current_grade'] for c in children if c.get('current_grade')]
    kid_grades = {c['name']: c['current_grade'] for c in children
                  if c.get('current_grade')}
    return apply_grade_mismatch_guard(
        items, grades, item_kind=item_kind, kid_grades=kid_grades,
        stale_grade_kids=stale_unconfirmed_kid_names(children))


# ---- the staleness predicate ----

def test_confirmed_this_school_year_is_not_stale():
    kids = [_kid('Ivy', '1st grade', confirmed=FRESH)]
    assert stale_unconfirmed_kid_names(kids) == set()


def test_never_confirmed_and_row_predates_the_year_is_stale():
    kids = [_kid('Ivy', '1st grade')]
    assert stale_unconfirmed_kid_names(kids) == {'ivy'}


def test_confirmation_from_a_previous_school_year_is_stale():
    kids = [_kid('Ivy', '1st grade', confirmed=STALE)]
    assert stale_unconfirmed_kid_names(kids) == {'ivy'}


def test_row_created_this_school_year_is_fresh_without_confirmation():
    """A parent who typed the grade in during the current year has given us a
    current-year value even though nothing stamped grade_confirmed_at."""
    kids = [_kid('Ivy', '1st grade', created=FRESH)]
    assert stale_unconfirmed_kid_names(kids) == set()


def test_auto_advance_this_year_is_fresh_but_still_our_guess():
    kids = [_kid('Ivy', '2nd grade', advanced=FRESH)]
    assert stale_unconfirmed_kid_names(kids) == set()


def test_no_timestamps_at_all_counts_as_stale():
    """Fail-open: the only consequence of being in this set is KEEPING."""
    assert stale_unconfirmed_kid_names([{'name': 'Ivy'}]) == {'ivy'}
    assert stale_unconfirmed_kid_names(['Ivy']) == {'ivy'}


def test_unparseable_stamp_counts_as_stale():
    kids = [_kid('Ivy', '1st grade', confirmed='not a date', created='???')]
    assert stale_unconfirmed_kid_names(kids) == {'ivy'}


def test_stamp_parser_accepts_every_shape_the_db_layers_return():
    """SQLite hands back TEXT; the Postgres path (database_pg.get_user_children,
    also SELECT *) hands back real datetime/date objects. Both must parse or
    every kid silently reads as stale on one of the two backends."""
    from datetime import date
    assert grade_utils._parse_stamp('2026-08-21 07:30:15') == datetime(2026, 8, 21, 7, 30, 15)
    assert grade_utils._parse_stamp('2026-08-21') == datetime(2026, 8, 21)
    assert grade_utils._parse_stamp('2026-08-21T07:30:15.123Z') == datetime(2026, 8, 21, 7, 30, 15)
    assert grade_utils._parse_stamp(datetime(2026, 8, 21, 7, 30, 15)) == datetime(2026, 8, 21, 7, 30, 15)
    assert grade_utils._parse_stamp(datetime(2026, 8, 21, 7, 30, 15, 123456)) == datetime(2026, 8, 21, 7, 30, 15)
    assert grade_utils._parse_stamp(date(2026, 8, 21)) == datetime(2026, 8, 21)
    assert grade_utils._parse_stamp(None) is None
    assert grade_utils._parse_stamp('') is None


def test_confirmed_kid_is_fresh_with_a_datetime_object_stamp():
    kids = [{'name': 'Ivy', 'current_grade': '1st grade',
             'grade_confirmed_at': YEAR_START + timedelta(days=1),
             'created_at': YEAR_START - timedelta(days=400)}]
    assert stale_unconfirmed_kid_names(kids) == set()


def test_predicate_never_raises():
    assert stale_unconfirmed_kid_names(None) == set()
    assert stale_unconfirmed_kid_names([None, 42, {'name': ''}]) == set()


def test_school_year_boundary_is_aug_20():
    assert school_year_start(datetime(2026, 8, 3)) == datetime(2025, 8, 20)
    assert school_year_start(datetime(2026, 8, 19)) == datetime(2025, 8, 20)
    assert school_year_start(datetime(2026, 8, 20)) == datetime(2026, 8, 20)
    assert school_year_start(datetime(2026, 12, 1)) == datetime(2026, 8, 20)
    assert school_year_start(datetime(2027, 1, 15)) == datetime(2026, 8, 20)


# ---- the guard, flag ON ----

def test_stale_unconfirmed_kid_is_never_hidden_when_on(monkeypatch):
    _on(monkeypatch)
    kids = [_kid('Ivy', '1st grade')]  # stale, unconfirmed
    kept, filtered = _run([{'title': '5th Grade Celebration', 'child': 'Ivy'}], kids)
    assert len(kept) == 1 and filtered == []


def test_confirmed_kid_keeps_the_filter_at_full_strength_when_on(monkeypatch):
    _on(monkeypatch)
    kids = [_kid('Ivy', '1st grade', confirmed=FRESH)]
    kept, filtered = _run([{'title': '5th Grade Celebration', 'child': 'Ivy'}], kids)
    assert kept == [] and len(filtered) == 1
    assert filtered[0]['_filter_reason'] == 'grade_mismatch'


def test_confirmed_kid_still_filtered_on_the_school_level_path(monkeypatch):
    """The division path (Prom / HS / MS, no explicit grade token) also stays
    at full strength for a confirmed kid."""
    _on(monkeypatch)
    kids = [_kid('Ivy', '1st grade', confirmed=FRESH)]
    kept, filtered = _run([{'title': 'Prom 2026', 'child': 'Ivy'}], kids)
    assert kept == [] and len(filtered) == 1


def test_stale_kid_is_not_hidden_on_the_school_level_path(monkeypatch):
    _on(monkeypatch)
    kids = [_kid('Ivy', '1st grade')]
    kept, filtered = _run([{'title': 'Prom 2026', 'child': 'Ivy'}], kids)
    assert len(kept) == 1 and filtered == []


def test_family_item_abstains_when_any_kid_is_stale(monkeypatch):
    """An unattributed row is judged against the household union, which is only
    as good as its weakest member."""
    _on(monkeypatch)
    kids = [_kid('Ivy', '1st grade', confirmed=FRESH), _kid('Otto', '3rd grade')]
    kept, filtered = _run([{'title': '5th Grade Celebration', 'child': 'Family'}], kids)
    assert len(kept) == 1 and filtered == []


def test_family_item_still_filtered_when_every_kid_is_confirmed(monkeypatch):
    _on(monkeypatch)
    kids = [_kid('Ivy', '1st grade', confirmed=FRESH),
            _kid('Otto', '3rd grade', confirmed=FRESH)]
    kept, filtered = _run([{'title': '5th Grade Celebration', 'child': 'Family'}], kids)
    assert kept == [] and len(filtered) == 1


def test_multi_kid_attribution_abstains_when_one_is_stale(monkeypatch):
    _on(monkeypatch)
    kids = [_kid('Ivy', '1st grade', confirmed=FRESH), _kid('Otto', '3rd grade')]
    kept, filtered = _run(
        [{'title': '5th Grade Celebration', 'child': 'Ivy,Otto'}], kids)
    assert len(kept) == 1 and filtered == []


def test_unrecognized_name_abstains_when_a_stale_kid_exists(monkeypatch):
    """A name we don't have on file falls through to the household union, so it
    inherits the union's staleness."""
    _on(monkeypatch)
    kids = [_kid('Ivy', '1st grade')]
    kept, filtered = _run(
        [{'title': '5th Grade Celebration', 'child': 'Cousin Ruth'}], kids)
    assert len(kept) == 1 and filtered == []


def test_confirmed_sibling_does_not_rescue_the_stale_sibling(monkeypatch):
    """Scope: the abstain is per-kid. A row naming the CONFIRMED kid is still
    filtered even though a stale sibling is in the household."""
    _on(monkeypatch)
    kids = [_kid('Ivy', '1st grade', confirmed=FRESH), _kid('Otto', '3rd grade')]
    kept, filtered = _run([{'title': 'Prom 2026', 'child': 'Ivy'}], kids)
    assert kept == [] and len(filtered) == 1


def test_abstain_is_keep_only_never_hides_something_new(monkeypatch):
    """The dominance property: turning the flag on can only move items from
    filtered to kept, never the other way."""
    kids = [_kid('Ivy', '1st grade'), _kid('Otto', '3rd grade', confirmed=FRESH)]
    titles = ['5th Grade Celebration', 'Prom 2026', 'Grades 6-8 Dance',
              'Kindergarten Orientation', 'Field Day for 1st and 2nd graders',
              'MS Arch Day', 'No classes (K-12 Clerical Day)']
    for child in ('Ivy', 'Otto', 'Family', '', 'Ivy,Otto'):
        items = [{'title': t, 'child': child} for t in titles]
        _off(monkeypatch)
        off_kept = {i['title'] for i in _run(
            [dict(i) for i in items], kids)[0]}
        _on(monkeypatch)
        on_kept = {i['title'] for i in _run(
            [dict(i) for i in items], kids)[0]}
        assert off_kept <= on_kept, (
            f"flag ON hid something OFF kept for child={child!r}: "
            f"{off_kept - on_kept}")


# ---- OFF byte-identity ----

@pytest.mark.parametrize('child', ['Ivy', 'Otto', 'Family', '', 'Ivy,Otto',
                                   'Cousin Ruth'])
@pytest.mark.parametrize('title', ['5th Grade Celebration', 'Prom 2026',
                                   'Grades 6-8 Dance', '1st Grade Concert',
                                   'No classes (K-12 Clerical Day)'])
def test_off_is_byte_identical_to_no_stale_set(monkeypatch, child, title):
    """OFF must equal the behavior of a caller that never passed a stale set."""
    _off(monkeypatch)
    kids = [_kid('Ivy', '1st grade'), _kid('Otto', '3rd grade', confirmed=FRESH)]
    grades = [c['current_grade'] for c in kids]
    kid_grades = {c['name']: c['current_grade'] for c in kids}
    item = {'title': title, 'child': child}

    with_set = apply_grade_mismatch_guard(
        [dict(item)], grades, item_kind='event', kid_grades=kid_grades,
        stale_grade_kids=stale_unconfirmed_kid_names(kids))
    without = apply_grade_mismatch_guard(
        [dict(item)], grades, item_kind='event', kid_grades=kid_grades)

    assert [len(x) for x in with_set] == [len(x) for x in without]
    assert ([i.get('_filter_reason') for i in with_set[1]]
            == [i.get('_filter_reason') for i in without[1]])


def test_stale_set_ignored_entirely_when_flag_off(monkeypatch):
    _off(monkeypatch)
    kids = [_kid('Ivy', '1st grade')]  # stale
    kept, filtered = _run([{'title': '5th Grade Celebration', 'child': 'Ivy'}], kids)
    assert kept == [] and len(filtered) == 1


def test_default_is_off():
    saved = os.environ.pop('GRADE_STALENESS_ABSTAIN', None)
    try:
        assert grade_utils._staleness_abstain_enabled() is False
    finally:
        if saved is not None:
            os.environ['GRADE_STALENESS_ABSTAIN'] = saved


# ---- registry ----

def test_both_flags_are_registered_as_bool():
    import web_server
    reg = {n: k for n, k, _c in web_server._KNOWN_FLAGS}
    for flag in ('GRADE_AGE_QUALIFIER_VETO', 'GRADE_STALENESS_ABSTAIN',
                 'GRADE_AGE_VETO_ENABLED'):
        assert reg.get(flag) == 'bool', f"{flag} missing/miskinded in _KNOWN_FLAGS"
