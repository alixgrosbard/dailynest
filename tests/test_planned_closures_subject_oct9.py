"""Oct 9 2026 delivered letters: planned days off were the SUBJECT in six of
twelve letters, even where they correctly did not lead as a schedule change.
Titles are the ones that shipped (the Momentum case is Allison's real
cancellation, reported the same week).

Rules (schedule_change_lead):
- a planned day off is never the subject while any other row can be;
- a teacher / staff institute day with "no school" is planned;
- a BARE closure ("Wildwood Schoolmates closed") is planned when another row
  of the SAME letter, on the same day, is the holiday or the school's
  published calendar day. Never the date alone (Astra: "a date that merely
  falls on a holiday proves nothing");
- a holiday-named extra class that "will not be held" is a cancellation.
"""
from datetime import date, datetime

import pytest

import schedule_change_lead as scl
from digest_sender import DigestSender

TODAY = date(2026, 10, 9)
MONDAY = '2026-10-12'


@pytest.fixture(autouse=True)
def _on(monkeypatch):
    monkeypatch.delenv('SCHEDULE_CHANGE_FIRST', raising=False)


def _sender():
    sender = DigestSender(gmail_client=None, base_url='https://dailynest.io',
                          database=None, user_id='u1')
    sender._v2_local_now_cache = datetime(2026, 10, 9, 7, 0)
    sender._evening_letter_active_cache = False
    return sender


PICTURE_DAY = {'title': 'Riverside: picture day', 'date': '2026-10-14',
               'time': '8:30 AM', '_editorial_layer': 'must_know'}
FORM = {'task': 'Return the field trip form', 'deadline': '2026-10-15',
        '_editorial_layer': 'must_know'}
HOLIDAY_ROW = {'title': "Indigenous Peoples' Day - school closed",
               'date': MONDAY, '_school_calendar': True,
               'source': 'school_calendar', '_school_calendar_kind': 'no_school',
               'description': 'Published school calendar'}

PLANNED_SUBJECTS = [
    "Bright Horizons: closed for Columbus/Indigenous People's Day",
    'Packer: No school (PD Day)',
    'Mitchell School: Madison County Institute (no school)',
]


def _letter(*events, actions=()):
    return {'_one_brain_two_layer': True,
            'events': [dict(e) for e in events],
            'action_items': [dict(a) for a in actions]}


def _subject(data):
    return _sender()._generate_subject_impl(data)


# ---------------------------------------------------------------- planned


@pytest.mark.parametrize('title', PLANNED_SUBJECTS)
def test_planned_day_off_is_planned_and_never_a_change(title):
    item = {'title': title, 'date': MONDAY}
    assert scl.is_planned_day_off(item)
    assert scl.is_planned_day_off_subject(item)
    assert not scl.is_schedule_change(item)
    assert scl.subject_lead([item], TODAY) == ''


@pytest.mark.parametrize('title', PLANNED_SUBJECTS)
def test_planned_day_off_is_not_the_subject_when_anything_else_is(title):
    closure = {'title': title, 'date': MONDAY, '_editorial_layer': 'must_know'}
    subject = _subject(_letter(closure, PICTURE_DAY))
    assert subject == 'DailyNest: Riverside: picture day'
    subject = _subject(_letter(closure, actions=[FORM]))
    assert subject == 'DailyNest: Return the field trip form'


def test_planned_day_off_is_the_subject_only_when_nothing_else_is_left():
    closure = {'title': 'Packer: No school (PD Day)', 'date': MONDAY,
               '_editorial_layer': 'must_know'}
    assert _subject(_letter(closure)) == 'DailyNest: Packer: No school (PD Day)'


def test_an_event_on_a_holiday_is_not_a_day_off_for_the_subject():
    parade = {'title': 'Columbus Day parade', 'date': MONDAY,
              '_editorial_layer': 'must_know'}
    assert not scl.is_planned_day_off_subject(parade)
    assert _subject(_letter(parade, PICTURE_DAY)) == (
        'DailyNest: Columbus Day parade')


def test_bare_institute_is_not_a_holiday():
    """Narrow: an 'Institute' that is not a day off stays an event."""
    item = {'title': 'Madison County Institute open house', 'date': MONDAY}
    assert not scl.is_planned_day_off(item)


@pytest.mark.parametrize('title', ['Teacher Institute Day',
                                   'Staff institute - no school'])
def test_institute_days(title):
    assert scl.is_planned_day_off({'title': title, 'date': MONDAY})


# ---------------------------------------- bare closure, evidence in the letter

WILDWOOD = {'title': 'Wildwood Schoolmates closed', 'date': MONDAY,
            '_editorial_layer': 'must_know'}


WILDWOOD_MAYA = dict(WILDWOOD, child='Maya')


@pytest.mark.parametrize('evidence', [
    dict(HOLIDAY_ROW,
         title="Wildwood: Indigenous Peoples' Day - school closed"),
    {'title': 'Wildwood: Columbus Day - no school', 'date': MONDAY},
    {'title': 'Wildwood: Fall break', 'date': '2026-10-09',
     'end_date': '2026-10-13'},
    {'title': "Indigenous Peoples' Day", 'date': MONDAY,
     'location': 'Wildwood Schoolmates'},
])
def test_bare_closure_is_planned_with_a_holiday_row_the_same_day(evidence):
    bare = dict(WILDWOOD)
    if evidence.get('location'):
        bare['location'] = evidence['location']
    _assert_planned(bare, evidence, [bare, evidence])


def test_bare_closure_is_planned_by_the_same_kids_school_day():
    evidence = dict(HOLIDAY_ROW, child='Maya')
    _assert_planned(WILDWOOD_MAYA, evidence, [WILDWOOD_MAYA, evidence])
    evidence = dict(HOLIDAY_ROW, _school_calendar_children=['Maya'])
    _assert_planned(WILDWOOD_MAYA, evidence, [WILDWOOD_MAYA, evidence])
    evidence = dict(HOLIDAY_ROW,
                    school_calendar_audience='["Maya", "Jack"]')
    _assert_planned(WILDWOOD_MAYA, evidence, [WILDWOOD_MAYA, evidence])


def _assert_planned(bare, evidence, rows):
    assert scl.is_planned_day_off(bare, rows)
    assert not scl.is_schedule_change(bare, 'event', rows)
    assert scl.subject_lead(rows, TODAY) == ''
    sections = [('Monday, Oct 12', [('event', dict(bare)),
                                    ('event', dict(evidence))])]
    assert scl.pull_to_top(sections, TODAY) == sections
    subject = _subject(_letter(bare, evidence, PICTURE_DAY))
    assert subject == 'DailyNest: Riverside: picture day'


def test_location_on_the_holiday_row_matches_the_bare_name():
    """The school can live only on the holiday row's place line."""
    evidence = {'title': "Indigenous Peoples' Day - school closed",
                'date': MONDAY, 'location': 'Wildwood Schoolmates',
                '_school_calendar': True}
    _assert_planned(dict(WILDWOOD), evidence, [dict(WILDWOOD), evidence])


def test_nameless_holiday_row_does_not_plan_a_bare_closure():
    """The bug: a holiday row naming no school, no location and no shared
    kid could be another school's day off."""
    rows = [WILDWOOD, HOLIDAY_ROW]
    assert not scl.is_planned_day_off(WILDWOOD, rows)
    assert scl.is_schedule_change(WILDWOOD, 'event', rows)
    assert scl.subject_lead(rows, TODAY) == WILDWOOD['title']
    for generic in ({'title': "Indigenous Peoples' Day", 'date': MONDAY},
                    {'title': 'Columbus Day - no school', 'date': MONDAY},
                    {'title': 'Fall break', 'date': MONDAY,
                     'end_date': '2026-10-13'}):
        assert not scl.is_planned_day_off(WILDWOOD, [WILDWOOD, generic])


def test_two_schools_one_day_only_the_named_school_is_planned():
    riverside = {'title': "Riverside: Indigenous Peoples' Day - school closed",
                 'date': MONDAY, '_editorial_layer': 'must_know'}
    rows = [WILDWOOD, riverside]
    assert not scl.is_planned_day_off(WILDWOOD, rows)
    assert scl.is_planned_day_off(riverside, rows)
    assert scl.subject_lead(rows, TODAY) == WILDWOOD['title']
    assert _subject(_letter(WILDWOOD, riverside)) == (
        'DailyNest: Wildwood Schoolmates closed')
    # Riverside is planned, so it never leads even with Wildwood as a peer.
    assert not scl.is_schedule_change(riverside, 'event', rows)


def test_same_school_stays_planned_and_another_school_still_leads():
    packer = {'title': 'Packer: No school (PD Day)', 'date': MONDAY}
    packer_bare = {'title': 'Packer closed', 'date': MONDAY}
    mitchell = {'title': 'Mitchell School closed', 'date': MONDAY,
                '_editorial_layer': 'must_know'}
    assert scl.is_planned_day_off(packer_bare, [packer_bare, packer])
    rows = [packer, packer_bare, mitchell]
    assert not scl.is_planned_day_off(mitchell, rows)
    assert scl.is_schedule_change(mitchell, 'event', rows)
    assert scl.subject_lead(rows, TODAY) == 'Mitchell School closed'
    assert _subject(_letter(packer, packer_bare, mitchell)) == (
        'DailyNest: Mitchell School closed')


def test_another_kids_school_does_not_plan_this_one():
    jack_day = {'title': 'Packer: Indigenous Peoples\' Day - school closed',
                'date': MONDAY, 'child': 'Jack', '_school_calendar': True,
                '_school_calendar_children': ['Jack']}
    maya = {'title': 'School closed', 'date': MONDAY, 'child': 'Maya'}
    assert not scl.is_planned_day_off(maya, [maya, jack_day])
    assert scl.is_schedule_change(maya, 'event', [maya, jack_day])


def test_a_kid_does_not_match_when_the_two_organisations_disagree():
    packer_day = {'title': 'Packer: Indigenous Peoples\' Day - school closed',
                  'date': MONDAY, 'child': 'Maya', '_school_calendar': True}
    assert not scl.is_planned_day_off(WILDWOOD_MAYA, [WILDWOOD_MAYA,
                                                      packer_day])


def test_family_or_blank_kid_proves_nothing():
    for kid in ('Family', '', 'Unknown', 'Both'):
        bare = dict(WILDWOOD, child=kid)
        evidence = dict(HOLIDAY_ROW, child=kid)
        assert not scl.is_planned_day_off(bare, [bare, evidence])


def test_numbered_schools_conflict():
    bare = {'title': 'PS 267 closed', 'date': MONDAY}
    other = {'title': 'PS 321: Columbus Day - no school', 'date': MONDAY}
    same = {'title': 'PS 267: Columbus Day - no school', 'date': MONDAY}
    assert not scl.is_planned_day_off(bare, [bare, other])
    assert scl.is_planned_day_off(bare, [bare, same])


def test_bare_closure_without_rows_keeps_the_old_answer():
    assert not scl.is_planned_day_off(WILDWOOD)
    assert scl.is_schedule_change(WILDWOOD)


@pytest.mark.parametrize('other', [
    # Not a day off: an activity or an event that happens on the holiday.
    {'title': 'Columbus Day parade', 'date': MONDAY},
    {'title': 'Momentum Sports: extra Indigenous Peoples Day class',
     'date': MONDAY},
    # A holiday on another day proves nothing about Monday.
    dict(HOLIDAY_ROW, date='2026-10-13'),
    # Another bare closure is not evidence either.
    {'title': 'Aftercare closed', 'date': MONDAY},
])
def test_bare_closure_still_leads_without_same_day_holiday_evidence(other):
    rows = [WILDWOOD, other]
    assert not scl.is_planned_day_off(WILDWOOD, rows)
    assert scl.is_schedule_change(WILDWOOD, 'event', rows)


def test_bare_school_closed_on_the_holiday_with_no_holiday_row_still_leads():
    """Astra: a date that merely falls on a holiday proves nothing."""
    closed = {'title': 'School closed', 'date': MONDAY}
    rows = [closed, PICTURE_DAY]
    assert not scl.is_planned_day_off(closed, rows)
    assert scl.subject_lead(rows, TODAY) == 'School closed'
    data = _letter(closed, PICTURE_DAY)
    sections = _sender()._one_brain_chronological_sections(data)
    assert scl.is_heading(sections[0][0])
    assert _subject(data) == 'DailyNest: School closed'


def test_closure_with_a_stated_cause_leads_even_beside_the_holiday():
    closed = {'title': 'School closed today due to water main break',
              'date': MONDAY}
    rows = [closed, HOLIDAY_ROW]
    assert not scl.is_planned_day_off(closed, rows)
    assert scl.subject_lead(rows, TODAY) == closed['title']


def test_closure_with_detail_is_not_bare():
    closed = {'title': 'Wildwood Schoolmates closed', 'date': MONDAY,
              'description': 'The building has no heat.'}
    assert not scl.is_planned_day_off(closed, [closed, HOLIDAY_ROW])


# ---------------------------------------------------- must stay a change

MOMENTUM = {'title': 'Momentum Sports: extra Indigenous Peoples Day class',
            'date': MONDAY, 'time': '10:00 AM',
            'description': 'Will not be held — not enough participants.'}


@pytest.mark.parametrize('item', [
    {'title': 'Soccer canceled Monday', 'date': MONDAY},
    {'title': 'School closed today due to water main break', 'date': MONDAY},
    MOMENTUM,
])
def test_real_changes_still_lead_and_are_the_subject(item):
    rows = [dict(item), HOLIDAY_ROW]
    assert not scl.is_planned_day_off(item, rows)
    assert scl.is_schedule_change(item, 'event', rows)
    assert scl.subject_lead(rows, TODAY) == item['title']
    data = _letter(item, HOLIDAY_ROW, PICTURE_DAY)
    sections = _sender()._one_brain_chronological_sections(data)
    assert scl.is_heading(sections[0][0])
    assert [i.get('title') for _k, i in sections[0][1]] == [item['title']]
    assert _subject(data) == 'DailyNest: ' + item['title']


@pytest.mark.parametrize('description', [
    'This class will not be held.',
    'Not enough players signed up.',
    'Cancelled for low enrollment.',
    'Insufficient enrollment this session.',
    'Not enough sign-ups.',
    'Not enough registrations, so no class.',
])
def test_low_enrollment_causes_are_unplanned(description):
    item = {'title': "Indigenous Peoples' Day clinic", 'date': MONDAY,
            'description': description}
    assert not scl.is_planned_day_off(item)


def test_extra_holiday_class_is_an_activity_not_a_day_off():
    item = {'title': 'Momentum Sports: extra Indigenous Peoples Day class',
            'date': MONDAY}
    assert not scl.is_planned_day_off(item)
    # Nothing in its words says it changed: an ordinary event.
    assert not scl.is_schedule_change(item)
