"""Shorthand calendar keys and complete coverage of published closure spans."""

from copy import deepcopy

import pytest

import oneshot_digest as od
import school_calendar as sc


SCHOOL = 'Heritage Preparatory School'
CHILDREN = [{'name': name, 'school': SCHOOL} for name in ['Alex', 'Blair', 'Casey']]


def writer(day, title='Heritage: Fall Break (no school)', **kw):
    return dict(title=title, date=day, child='Unknown', location=SCHOOL, **kw)


def calendar(day='2026-10-12', end='2026-10-13', **kw):
    row = dict(title='Fall Break - no school', date=day, end_date=end,
               child='Family', location=SCHOOL, _school_calendar=True,
               _school_calendar_kind='no_school', _school_calendar_key='heritage',
               _school_calendar_children=['Alex', 'Blair', 'Casey'],
               source='school_calendar', description='Published school calendar')
    row.update(kw)
    return row


def fold(rows):
    parsed = {'events': deepcopy(rows), 'action_items': []}
    od._one_brain_fold_paraphrase_twins(parsed, CHILDREN)
    return parsed['events']


def test_saved_five_rows_keep_three_occurrences_and_noon_clock():
    rows = [writer('2026-10-09 12:00', 'Heritage: noon dismissal (end of Q1)',
                   time='12:00 PM'),
            writer('2026-10-12'), writer('2026-10-13'),
            calendar('2026-10-09', '2026-10-09', title='Noon dismissal, end of Q1',
                     time='', _school_calendar_kind='half_day'), calendar()]
    result = fold(rows)
    assert len(result) == 3
    assert sorted(r['date'][:10] for r in result) == ['2026-10-09', '2026-10-12', '2026-10-13']
    assert next(r for r in result if r['date'][:10] == '2026-10-09')['time'] == '12:00 PM'
    assert fold(result) == result


@pytest.mark.parametrize('changes', [
    {'location': 'Heritage Preparatory School North Campus'},
    {'location': 'Another Preparatory School'},
    {'title': 'Heritage: 2nd grade Fall Break (no school)'},
    {'child': 'Alex'},
    {'time': '1:00 PM'},
])
def test_span_is_not_suppressed_by_wrong_school_grade_child_or_time(changes):
    a, b = writer('2026-10-12'), writer('2026-10-13')
    b.update(changes)
    span = calendar(time='12:00 PM')
    result = fold([a, b, span])
    # The span stays. The plain Oct 12 row is that same break said again,
    # so it does not print. The Oct 13 row differs by school, grade, kid,
    # or time, so it stays.
    assert any(r.get('end_date') == '2026-10-13' for r in result)
    assert len(result) == 2
    assert any(r.get('date', '')[:10] == '2026-10-13' for r in result)


@pytest.mark.parametrize('rows', [
    [writer('2026-10-12')],
    [writer('2026-10-13')],
    [writer('2026-10-12', end_date='2026-10-13')],
])
def test_incomplete_range_coverage_keeps_entire_published_span(rows):
    span = calendar(end='2026-10-14')
    result = fold(rows + [span])
    # The full span stays even when the letter only has part of it. A
    # single day of that same break does not also print. A shorter span
    # is a different shape and stays beside it.
    assert any(r.get('end_date') == '2026-10-14' for r in result)
    assert len(result) == (2 if rows[0].get('end_date') else 1)


def test_complete_range_can_be_covered_by_multiple_partial_ranges():
    rows = [writer('2026-10-12', end_date='2026-10-13'),
            writer('2026-10-14'), calendar(end='2026-10-14')]
    result = fold(rows)
    assert len(result) == 2
    assert {r['date'] for r in result} == {'2026-10-12', '2026-10-14'}


def test_school_numbers_remain_distinct():
    a = writer('2026-10-12')
    a['location'] = 'Public School (267)'
    b = writer('2026-10-13')
    b['location'] = 'Public School (267)'
    span = calendar(location='Public School (268)', _school_calendar_key='public-school-268')
    assert len(fold([a, b, span])) == 3


def test_calendar_with_unique_description_is_not_discarded():
    span = calendar(description='Campus closed. Staff must report for training.')
    result = fold([writer('2026-10-12'), writer('2026-10-13'), span])
    # The extra sentence lives on the span. The single days are the same
    # break, so the span is what prints.
    assert len(result) == 1
    assert result[0].get('description') == 'Campus closed. Staff must report for training.'


class SchoolDB:
    def list_school_calendars(self):
        return [{'id': 1, 'school_key': 'heritage', 'school_name': SCHOOL, 'status': 'active'}]

    def get_school_calendar_by_key(self, key):
        return self.list_school_calendars()[0] if key == 'heritage' else None

    def get_school_calendar_events_for_user(self, *args, **kw):
        return [dict(school_key='heritage', school_name=SCHOOL, date='2026-10-09',
                     title='Noon dismissal, end of Q1', kind='half_day'),
                dict(school_key='heritage', school_name=SCHOOL, date='2026-10-12',
                     end_date='2026-10-13', title='Fall Break - no school', kind='no_school')]


def test_new_intake_stamps_existing_dates_without_inserting_shorthand_twins(monkeypatch):
    monkeypatch.setattr(sc, 'user_context', lambda *a: None)
    rows = [writer('2026-10-09 12:00', 'Heritage: noon dismissal (end of Q1)', time='12:00 PM'),
            writer('2026-10-12'), writer('2026-10-13')]
    result = sc.merge_stored_school_days(SchoolDB(), 'test', {'events': rows}, CHILDREN, '2026-09-13')
    assert len(result['events']) == 3
    assert result['events'][0]['time'] == '12:00 PM'
    assert all(r.get('_school_calendar') for r in result['events'])


def test_new_intake_does_not_treat_first_day_as_coverage_for_whole_range(monkeypatch):
    monkeypatch.setattr(sc, 'user_context', lambda *a: None)
    result = sc.merge_stored_school_days(
        SchoolDB(), 'test', {'events': [writer('2026-10-12')]}, CHILDREN, '2026-09-13')
    assert any(r.get('end_date') == '2026-10-13' for r in result['events'])


@pytest.mark.parametrize('end', ['not a date', '2026-10-11', '2028-10-13'])
def test_invalid_or_unbounded_explicit_range_never_uses_first_day_fallback(end):
    row = {'date': '2026-10-12', 'end_date': end, 'title': 'Fall Break - no school', 'kind': 'no_school'}
    assert sc._existing_covers_published_rows(
        [writer('2026-10-12')], row, 'heritage', SCHOOL,
        ['Alex', 'Blair', 'Casey'], ['Alex', 'Blair', 'Casey']) == []
