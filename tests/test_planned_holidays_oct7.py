"""Oct 7 2026 delivered letters: planned holidays still led as "schedule
changes". Titles are the ones that shipped.

Causes (schedule_change_lead.is_planned_day_off):
- a curly apostrophe ("Peoples’") and non-ASCII hyphens or slashes that
  the holiday / conference patterns never read;
- a bare "no camp" title whose holiday sat only in its detail line or in its
  date (the second Monday of October);
- bare weather words in a detail line turning a named holiday into news.
"""
from datetime import date

import pytest

import schedule_change_lead as scl


@pytest.mark.parametrize('item', [
    {'title': 'Allen-Stevenson: no camp'},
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
])
def test_oct7_real_changes_still_lead(item):
    item = dict({'date': '2026-10-12'}, **item)
    assert not scl.is_planned_day_off(item)
    assert scl.is_schedule_change(item)
    assert scl.subject_lead([item], date(2026, 10, 7)) == item['title']


def test_named_holiday_dates_are_the_ones_the_calendar_fixes():
    assert scl._is_named_holiday_date(date(2026, 10, 12))   # 2nd Mon Oct
    assert scl._is_named_holiday_date(date(2026, 5, 25))    # Memorial Day
    assert scl._is_named_holiday_date(date(2026, 11, 26))   # Thanksgiving
    assert not scl._is_named_holiday_date(date(2026, 10, 13))
    assert not scl._is_named_holiday_date(date(2026, 10, 19))
