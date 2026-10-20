"""Equivalent school keys share a comparison identity, not durable controls."""
import copy

import pytest

import oneshot_digest as od
import school_calendar as sc


CANONICAL = 'ethical-culture-fieldston'
LEGACY = 'ethical-culture-fieldston-school'
DAY = '2026-09-21'


def calendar_row(key=LEGACY, **changes):
    row = {
        'title': 'Yom Kippur: School closed', 'date': DAY, 'child': 'Family',
        'location': 'Ethical Culture Fieldston School',
        'source': 'school_calendar', '_school_calendar': True,
        'school_calendar_key': key, 'school_calendar_audience': '["Sam", "Alex"]',
        'event_id': 'existing-school-control',
        'source_subject': 'Published school calendar',
        'source_url': 'https://www.ecfs.org/calendar/',
    }
    row.update(changes)
    return row


@pytest.mark.parametrize('field', ['_school_calendar_key', 'school_calendar_key'])
@pytest.mark.parametrize('existing_key,target_key', [
    (LEGACY, CANONICAL), (CANONICAL, LEGACY), ('ecfs.org', LEGACY),
])
def test_published_day_reuses_equivalent_school_row_without_rewriting_identity(
        field, existing_key, target_key):
    row = calendar_row()
    row.pop('school_calendar_key')
    row[field] = existing_key
    before = copy.deepcopy(row)
    assert sc._existing_covers_published_day(
        [row], DAY, 'Yom Kippur', target_key,
        eligible_names=['Sam', 'Alex'], family_names=['Sam', 'Alex']) is row
    assert row == before


def test_published_day_recognizes_location_when_target_uses_legacy_key():
    row = calendar_row()
    row.pop('school_calendar_key')
    assert sc._existing_covers_published_day(
        [row], DAY, 'Yom Kippur', LEGACY,
        eligible_names=['Sam', 'Alex'], family_names=['Sam', 'Alex']) is row


@pytest.mark.parametrize('other_key', [CANONICAL, 'ecfs.org'])
def test_finalizer_folds_equivalent_school_keys_preserving_surviving_control(other_key):
    original = calendar_row()
    duplicate = calendar_row(other_key, event_id='duplicate-control')
    parsed = {'events': [original, duplicate]}
    result = od.finalize_one_brain_letter(parsed, [], today_iso='2026-09-13')
    assert len(result['events']) == 1
    assert result['events'][0]['school_calendar_key'] == LEGACY
    assert result['events'][0]['event_id'] == 'existing-school-control'
    assert result['events'][0]['school_calendar_audience'] == '["Sam", "Alex"]'
    assert duplicate['school_calendar_key'] == other_key
    assert duplicate['event_id'] == 'duplicate-control'


@pytest.mark.parametrize('changes', [
    {'school_calendar_key': 'south-academy', 'location': 'South Academy'},
    {'school_calendar_key': 'ethical-culture-fieldston-north-campus',
     'location': 'Ethical Culture Fieldston North Campus'},
    {'date': '2026-09-22'},
    {'school_calendar_audience': '["Other"]'},
    {'child': 'Other', 'school_calendar_audience': '["Other"]'},
])
def test_key_normalization_does_not_merge_other_schools_dates_or_children(changes):
    row = calendar_row(CANONICAL)
    row.update(changes)
    result = od.finalize_one_brain_letter(
        {'events': [calendar_row(), row]}, [], today_iso='2026-09-13')
    assert len(result['events']) == 2
    assert sc._existing_covers_published_day(
        [row], DAY, 'Yom Kippur', LEGACY,
        eligible_names=['Sam', 'Alex'], family_names=['Sam', 'Alex']) is None


def test_finalizer_keeps_named_children_separate_with_equivalent_school_keys():
    # Each row is its own kid's calendar day, and the audience is the
    # proof the kid-tag rule reads -- a two-kid audience would be the
    # whole school's day and would fold (Meg Vlasto, 2026-09-21).
    result = od.finalize_one_brain_letter({'events': [
        calendar_row(child='Sam', school_calendar_audience='["Sam"]'),
        calendar_row(CANONICAL, child='Alex',
                     school_calendar_audience='["Alex"]'),
    ]}, [{'name': 'Sam'}, {'name': 'Alex'}], today_iso='2026-09-13')
    assert {row['child'] for row in result['events']} == {'Sam', 'Alex'}


@pytest.mark.parametrize('stored', [False, True])
def test_merge_reuses_legacy_row_without_changing_its_persistence_scope(tmp_path, stored):
    from database import Database

    children = [{'name': name, 'school': 'ECFS'} for name in ['Sam', 'Alex']]
    original = calendar_row()
    parsed = {'events': [original]}
    if stored:
        db = Database(db_path=str(tmp_path / 'calendar-alias.db'))
        uid = db.create_user('calendar-alias@example.com', 'calendar-alias', 'Parent')
        for child in children:
            db.add_child(uid, child['name'], school=child['school'])
        sc.apply_dates(db, 'ECFS', 'Ethical Culture Fieldston School', [
            {'date': DAY, 'title': 'Yom Kippur', 'kind': 'no_school'},
        ], source='web', feed_url='https://www.ecfs.org/calendar/', user_id=uid)
        result = sc.merge_stored_school_days(db, uid, parsed, children, '2026-09-13')
    else:
        result = sc.merge_published_school_days(parsed, children, '2026-09-13')
    matches = [row for row in result['events'] if row['date'] == DAY]
    assert matches == [original]
    assert od._school_calendar_persist_scope(original) == {
        'school_calendar_key': LEGACY,
        'school_calendar_audience': '["Alex", "Sam"]',
    }
    assert original['event_id'] == 'existing-school-control'


@pytest.mark.parametrize('order', [(0, 1, 2), (2, 0, 1), (1, 2, 0)])
def test_unrelated_calendar_closure_does_not_split_school_event_twins(order):
    rows = [calendar_row(), {
        'title': 'Ethical Culture Fieldston School: Pre-K Transition, Whole Group',
        'date': '2026-09-14', 'time': '9:00 AM', 'child': 'Sam',
    }, {
        'title': 'ECFS Pre-K: whole-group morning',
        'date': '2026-09-14', 'time': '9:00 AM', 'child': 'Sam',
    }]
    # Sam is the only Pre-K kid on the roster, so "Pre-K" is the grade
    # band that proves his pill to the kid-tag rule.
    result = od.finalize_one_brain_letter(
        {'events': [rows[i] for i in order]},
        [{'name': 'Sam', 'school': 'Ethical Culture Fieldston School',
          'current_grade': 'Pre-K'},
         {'name': 'Alex', 'school': 'Ethical Culture Fieldston School',
          'current_grade': '3'}],
        today_iso='2026-09-13')
    assert len(result['events']) == 2
    morning = [row for row in result['events'] if row['date'] == '2026-09-14']
    assert len(morning) == 1
    assert morning[0]['child'] == 'Sam'
    assert morning[0]['time'] == '9:00 AM'
    assert not morning[0].get('_school_calendar')
    assert [row['event_id'] for row in result['events'] if row['date'] == DAY] == [
        'existing-school-control']


def test_matching_email_closure_still_folds_into_its_calendar_scope():
    result = od.finalize_one_brain_letter({'events': [
        calendar_row(title='Yom Kippur School closed'), {
        'title': 'Ethical Culture Fieldston School: Yom Kippur School closed',
        'date': DAY, 'child': 'Family',
    }]}, [{'name': 'Sam', 'school': 'Ethical Culture Fieldston School'},
          {'name': 'Alex', 'school': 'Ethical Culture Fieldston School'}],
        today_iso='2026-09-13')
    assert len(result['events']) == 1
    assert result['events'][0]['event_id'] == 'existing-school-control'


def test_numbered_school_legacy_key_is_recognized_from_exact_school_name():
    school = 'East Side Elementary School (PS 267)'
    key = 'east-side-elementary-school-ps-267'
    row = {'title': 'Yom Kippur School closed', 'date': DAY,
           'child': 'Sam', 'location': school}
    assert sc._row_names_this_school(row, key)
    assert sc._existing_covers_published_day(
        [row], DAY, 'Yom Kippur', key, eligible_names=['Sam']) is row
    calendar = calendar_row(key, location=school, child='Sam',
                            school_calendar_audience='["Sam"]')
    canonical = calendar_row('east-side', location=school, child='Sam',
                             school_calendar_audience='["Sam"]')
    assert od._one_brain_calendar_scope(calendar) == od._one_brain_calendar_scope(canonical)
    assert not sc._row_names_this_school(dict(row, location='East Side Elementary School (PS 268)'), key)
    other = calendar_row('east-side-elementary-school-ps-268',
                         location='East Side Elementary School (PS 268)', child='Sam',
                         school_calendar_audience='["Sam"]')
    assert od._one_brain_calendar_scope(calendar) != od._one_brain_calendar_scope(other)


def placerita_pair():
    return [calendar_row('placerita', title='Veterans Day - holiday',
                         date='2026-11-11', location='Placerita Junior High',
                         child='Sam', school_calendar_audience='["Sam"]',
                         _school_calendar_kind='no_school'), {
        'title': 'Placerita Junior High: Veterans Day (no school)',
        'date': '2026-11-11', 'child': 'Sam', 'location': 'Placerita Junior High',
    }]


def test_same_published_holiday_folds_exact_occasion_despite_closure_label():
    rows = placerita_pair()
    result = od.finalize_one_brain_letter({'events': rows},
        [{'name': 'Sam', 'school': 'Placerita Junior High'}], today_iso='2026-11-01')
    assert len(result['events']) == 1
    assert result['events'][0]['event_id'] == 'existing-school-control'
    assert result['events'][0]['school_calendar_key'] == 'placerita'


@pytest.mark.parametrize('changes', [
    {'title': 'Placerita Junior High: Memorial Day (no school)'},
    {'title': 'Placerita Junior High: Veterans Day morning service (no school)'},
    {'title': 'Placerita Junior High: Veterans Day Grade 6 (no school)'},
    {'title': 'Placerita Junior High: Veterans Day half day (no school)'},
    {'title': 'Placerita Junior High: Veterans Day holiday postponed'},
    {'child': 'Alex'}, {'date': '2026-11-12'}, {'end_date': '2026-11-12'},
    {'location': 'South Academy'},
])
def test_closure_fold_preserves_conflicting_occasions_scope_and_details(changes):
    rows = placerita_pair()
    rows[1].update(changes)
    result = od.finalize_one_brain_letter({'events': rows},
        [{'name': 'Sam', 'school': 'Placerita Junior High'}, {'name': 'Alex'}],
        today_iso='2026-11-01')
    assert len(result['events']) == 2
