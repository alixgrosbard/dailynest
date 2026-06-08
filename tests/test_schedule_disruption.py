"""Comprehensive schedule-disruption recognition — the structural fix so a
dismissal/early-release/half-day/closure is never buried, regardless of how the
school worded it (not just titles containing 'dismiss')."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from schedule_disruption import is_schedule_disruption


def test_dismissal_forms():
    assert is_schedule_disruption('all students dismissed immediately following assembly')
    assert is_schedule_disruption('Early Dismissal Tuesday')
    assert is_schedule_disruption('School dismisses at 11:30')
    assert is_schedule_disruption('Noon dismissal on the last day')


def test_other_phrasings_a_keyword_patch_would_miss():
    # these contain NO 'dismiss' word — the whole point of the structural fix
    assert is_schedule_disruption('Half Day Friday')
    assert is_schedule_disruption('Early release at noon')
    assert is_schedule_disruption('Students will be let out early')
    assert is_schedule_disruption('Delayed opening tomorrow')
    assert is_schedule_disruption('Two-hour delay due to weather')
    assert is_schedule_disruption('No school Monday')
    assert is_schedule_disruption('School ends early on the last day')
    assert is_schedule_disruption('Kids sent home early')


def test_caught_via_description_when_title_is_bland():
    # a bare "Closing Assembly" title is NOT itself a disruption...
    assert not is_schedule_disruption('Closing Assembly')
    # ...but with the dismissal in the DESCRIPTION it must be caught
    assert is_schedule_disruption('Closing Assembly',
                                  'Students dismissed at 11:30am after the assembly')


def test_normal_schoolwide_items_are_not_disruptions():
    assert not is_schedule_disruption('All School Shabbat Dinner')
    assert not is_schedule_disruption('Spring Concert', 'Doors open at 6pm')
    assert not is_schedule_disruption('Annual Fund Gift Deadline')
    assert not is_schedule_disruption('Picture Day')
    assert not is_schedule_disruption('Field Day on the East River fields')
    assert not is_schedule_disruption('Teacher Appreciation Week')


def test_safe_on_empty():
    assert not is_schedule_disruption()
    assert not is_schedule_disruption('', None, '   ')
