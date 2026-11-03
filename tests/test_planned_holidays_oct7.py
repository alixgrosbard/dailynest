"""Oct 7 2026 delivered letters: planned holidays still led as "schedule
changes". Titles are the ones that shipped.

Causes (schedule_change_lead.is_planned_day_off):
- a curly apostrophe ("Peoples’") and non-ASCII hyphens or slashes that
  the holiday / conference patterns never read;
- a bare "no camp" title whose holiday sat only in its detail line;
- bare weather words in a detail line turning a named holiday into news.
"""
from datetime import date

import pytest

import schedule_change_lead as scl


@pytest.mark.parametrize('item', [
    {'title': 'Allen-Stevenson: no camp', 'date': '2026-10-14',
     'description': "Camp closed for Indigenous Peoples' Day"},
    {'title': 'Allen-Stevenson: Indigenous Peoples’ Day - building closed'},
    {'title': "Allen-Stevenson: Indigenous Peoples' Day - building closed"},
    {'title': 'Columbus/Indigenous Peoples’ Day: school closed'},
    {'title': 'Columbus Day closures',
     'description': 'Weather permitting, enjoy the long weekend.'},
    {'title': 'Keewaydin: Parent-teacher conferences (no school)'},
    {'title': 'Keewaydin: Parent‑teacher conferences (no school)'},
    {'title': 'Keewaydin: Parent/Teacher conferences (no school)'},
])
def test_oct7_planned_holidays_never_lead(item):
    item = dict({'date': '2026-10-12'}, **item)
    assert scl.is_planned_day_off(item)
    assert not scl.is_schedule_change(item)
    assert scl.subject_lead([item], date(2026, 10, 5)) == ''
    sections = [('Monday, Oct 12', [('event', item)])]
    assert scl.pull_to_top(sections, date(2026, 10, 5)) == sections


@pytest.mark.parametrize('item', [
    {'title': 'Soccer canceled Monday'},
    {'title': 'Soccer canceled Monday', 'description': 'Columbus Day'},
    {'title': 'Early dismissal today due to weather'},
    {'title': 'School closed today due to water main break'},
    {'title': 'Allen-Stevenson: no camp', 'date': '2026-10-14'},
    {'title': 'Indigenous Peoples’ Day - building closed',
     'status': 'canceled'},
    {'title': 'Columbus Day - school closed',
     'description': 'Now closed due to a power outage as well.'},
    {'title': 'Parent-teacher conferences (no school) moved to Thursday'},
    {'title': 'Cross Country: no practice Columbus Day'},
    # Astra's review of ed46f1a2: a date that falls on a holiday is not
    # proof the closure was planned.
    {'title': 'Allen-Stevenson: no camp'},
    {'title': 'School closed'},
    {'title': 'School closed', 'description': 'The boiler broke overnight.'},
    {'title': 'School closed',
     'description': 'Snow has made the roads unsafe.'},
    {'title': 'School closed', 'description': 'The building has no heat.'},
    {'title': "Indigenous Peoples' Day - school closed",
     'description': 'The building has no heat, so the make-up day is off.'},
])
def test_oct7_real_changes_still_lead(item):
    item = dict({'date': '2026-10-12'}, **item)
    assert not scl.is_planned_day_off(item)
    assert scl.is_schedule_change(item)
    assert scl.subject_lead([item], date(2026, 10, 7)) == item['title']


def test_published_calendar_holiday_stays_planned_on_the_same_date():
    """The source-backed path: the school's own calendar row is planned."""
    item = {'title': 'School closed', 'date': '2026-10-12',
            '_school_calendar': True, 'source': 'school_calendar',
            'kind': 'no_school'}
    assert scl.is_planned_day_off(item)
    assert not scl.is_schedule_change(item)


def test_weather_permitting_is_not_a_cause():
    item = {'title': 'Columbus Day - no school', 'date': '2026-10-12',
            'description': 'Weather permitting, the fair is Saturday.'}
    assert scl.is_planned_day_off(item)


@pytest.mark.parametrize('item', [
    # Astra's review of ecfa8e88: "closed today / tomorrow" is how a holiday
    # notice talks, not a cause.
    {'title': 'Columbus Day: school closed',
     'description': 'School is closed today for Columbus Day.'},
    {'title': 'Columbus Day: school closed',
     'description': 'Enjoy the holiday. School is closed tomorrow.'},
    {'title': 'School closed', '_school_calendar': True,
     'source': 'school_calendar', 'kind': 'no_school',
     'description': 'School is closed today for the planned holiday.'},
    {'title': 'Winter break - no school',
     'description': 'Have a safe and snowy holiday!'},
])
def test_holiday_notices_saying_closed_today_stay_planned(item):
    item = dict({'date': '2026-10-12'}, **item)
    assert scl.is_planned_day_off(item)
    assert not scl.is_schedule_change(item)
    assert scl.subject_lead([item], date(2026, 10, 7)) == ''


@pytest.mark.parametrize('desc', [
    'School is closed today because the boiler broke.',
    'School is closed tomorrow: no heat in the building.',
    'Snow day: school is closed today.',
    'Closed today due to the snow.',
    'Closed unexpectedly this morning.',
])
def test_real_causes_still_override_a_holiday_or_calendar(desc):
    for extra in ({'title': 'Columbus Day: school closed'},
                  {'title': 'School closed', '_school_calendar': True,
                   'source': 'school_calendar', 'kind': 'no_school'}):
        item = dict({'date': '2026-10-12', 'description': desc}, **extra)
        assert not scl.is_planned_day_off(item)
        assert scl.is_schedule_change(item)
