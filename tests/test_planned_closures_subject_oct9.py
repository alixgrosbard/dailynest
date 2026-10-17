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
- a holiday-named extra class that "will not be held" is a cancellation;
- the same-day evidence must be the SAME school: one shared word ("Brooklyn",
  "Saint", "Country Day") is two places (Astra, PR 624);
- an activity off because of a holiday its own words name is planned (Alix:
  "Planned, if it says holiday").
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


# ------------------------------- two schools, one day: one word is not proof
# Astra, PR 624: a holiday at one school must never make a real closure at
# another school look planned. Sharing one word ("Brooklyn", "Saint",
# "West Side", "Country Day", "Montgomery County") is two places.

@pytest.mark.parametrize('bare_title, holiday_title', [
    ('Brooklyn Friends closed',
     "Brooklyn Tech: Indigenous Peoples' Day - no school"),
    ("Saint Ann's closed", "Saint Paul's: Columbus Day (no school)"),
    ("St. Ann's closed", "St. Paul's: Columbus Day (no school)"),
    ('West Side YMCA closed',
     'West Side Montessori: Columbus Day (school closed)'),
    ('Rye Country Day closed',
     'Greenwich Country Day: Columbus Day (no school)'),
    ('New York Kids Club closed',
     'New York City Public Schools: Columbus Day (no school)'),
    ('Montgomery County Rec closed',
     "Montgomery County Public Schools: Indigenous Peoples' Day (no school)"),
    ('PS 321 closed', "PS 267: Indigenous Peoples' Day - no school"),
])
def test_a_shared_word_is_not_the_same_school(bare_title, holiday_title):
    bare = {'title': bare_title, 'date': MONDAY,
            '_editorial_layer': 'must_know'}
    holiday = {'title': holiday_title, 'date': MONDAY}
    rows = [bare, holiday]
    assert not scl.is_planned_day_off(bare, rows)
    assert scl.is_schedule_change(bare, 'event', rows)
    assert scl.subject_lead(rows, TODAY) == bare_title
    # The named school's own holiday is still planned.
    assert scl.is_planned_day_off(holiday, rows)


def test_two_kids_two_schools_the_other_kids_holiday_proves_nothing():
    bare = {'title': 'School closed', 'date': MONDAY, 'child': 'Jack',
            '_editorial_layer': 'must_know'}
    lucie_off = {'title': "Riverside: Indigenous Peoples' Day - no school",
                 'date': MONDAY, 'child': 'Lucie'}
    rows = [bare, lucie_off]
    assert not scl.is_planned_day_off(bare, rows)
    assert scl.subject_lead(rows, TODAY) == 'School closed'


def test_same_kid_but_two_named_places_proves_nothing():
    """Jack's school is off; Jack's daycare being closed is its own news."""
    bare = {'title': 'Wildwood Schoolmates closed', 'date': MONDAY,
            'child': 'Jack', '_editorial_layer': 'must_know'}
    jack_off = {'title': "Riverside: Indigenous Peoples' Day - no school",
                'date': MONDAY, 'child': 'Jack'}
    assert not scl.is_planned_day_off(bare, [bare, jack_off])


def test_same_kid_school_closed_beside_his_schools_holiday_is_planned():
    bare = {'title': 'School closed', 'date': MONDAY, 'child': 'Jack'}
    jack_off = {'title': "Riverside: Indigenous Peoples' Day - no school",
                'date': MONDAY, 'child': 'Jack'}
    assert scl.is_planned_day_off(bare, [bare, jack_off])


@pytest.mark.parametrize('bare_title, holiday_title', [
    ('ECFS closed',
     "Ethical Culture Fieldston School: Indigenous Peoples' Day (no school)"),
    ("St. Paul's closed", "Saint Paul's: Columbus Day (no school)"),
    ('Packer Collegiate closed', 'Packer Collegiate: No school (PD Day)'),
])
def test_the_same_school_by_another_spelling_is_planned(bare_title,
                                                         holiday_title):
    bare = {'title': bare_title, 'date': MONDAY}
    holiday = {'title': holiday_title, 'date': MONDAY}
    assert scl.is_planned_day_off(bare, [bare, holiday])


def test_published_calendar_keys_that_differ_prove_nothing():
    bare = {'title': 'Wildwood Schoolmates closed', 'date': MONDAY,
            '_school_calendar_key': 'riverside'}
    holiday = {'title': 'Wildwood: Columbus Day - no school',
               'date': MONDAY, '_school_calendar': True,
               '_school_calendar_key': 'wildwood-schoolmates'}
    assert not scl.is_planned_day_off(bare, [bare, holiday])


# ------------------------- an activity off BECAUSE of the holiday it names
# Alix 2026-10-09, on "PYA Fall Baseball: no session" and "PYA: intramurals
# canceled Columbus Day weekend": "Planned, if it says holiday."

@pytest.mark.parametrize('title, description', [
    ('PYA: intramurals canceled Columbus Day weekend', ''),
    ('PYA Fall Baseball: no session',
     'No session this weekend for Columbus Day.'),
    ('WSLL Bulls: no game (holiday weekend)', ''),
    ('No practice Monday (Columbus Day)', ''),
    ('Hebrew school: no class (Yom Kippur)', ''),
    ('Robotics: no practice over the long weekend', ''),
])
def test_activity_off_for_the_named_holiday_is_planned(title, description):
    item = {'title': title, 'date': MONDAY, 'description': description,
            '_editorial_layer': 'must_know'}
    assert scl.is_planned_day_off(item)
    assert scl.is_planned_day_off_subject(item)
    assert not scl.is_schedule_change(item)
    assert scl.subject_lead([item], TODAY) == ''
    assert _subject(_letter(item, PICTURE_DAY)) == (
        'DailyNest: Riverside: picture day')
    # A writer's "canceled" status does not make it news when the row's own
    # words say the holiday is why.
    assert not scl.is_schedule_change(dict(item, status='canceled'))


@pytest.mark.parametrize('title, description', [
    # No reason given: still news.
    ('PYA Fall Baseball: no session', ''),
    # The holiday is the event, not the reason.
    ('Columbus Day Parade canceled', ''),
    ('Columbus Day Weekend Tournament canceled', ''),
    # Another cause stated beside the holiday.
    ('Soccer canceled for Columbus Day due to rain', ''),
    ('Soccer: no practice', 'Rained out over the holiday weekend.'),
    ('Chess: no class (holiday)', 'Not enough sign-ups this week.'),
    # Moved, not off.
    ('Practice moved for Columbus Day', ''),
    # An extra class held ON the holiday, then canceled.
    ('Momentum Sports: extra Indigenous Peoples Day class canceled', ''),
])
def test_activity_off_without_the_holiday_as_reason_still_leads(title,
                                                                description):
    item = {'title': title, 'date': MONDAY, 'description': description}
    assert not scl.is_planned_day_off(item)
    assert scl.is_schedule_change(item)
    assert scl.subject_lead([item], TODAY) == title


# ------------------------------------- shapes from the Oct 9 delivered replay

@pytest.mark.parametrize('title, description', [
    ('Little Acres: Holiday - closed', 'No school and no childcare.'),
    ('Donald Elementary: student holiday (teacher workday)',
     'No school for a teacher workday.'),
    ('Donald Elementary: holiday (no school)',
     'Published school calendar; no school.'),
    ('Bradfield: Professional exchange day - student holiday', ''),
    ('Holiday - schools closed', ''),
])
def test_rows_that_say_holiday_are_planned_and_never_the_subject(
        title, description):
    item = {'title': title, 'date': MONDAY, 'description': description,
            '_editorial_layer': 'must_know'}
    assert scl.is_planned_day_off(item)
    assert scl.is_planned_day_off_subject(item)
    assert not scl.is_schedule_change(item)
    assert _subject(_letter(item, PICTURE_DAY)) == (
        'DailyNest: Riverside: picture day')


@pytest.mark.parametrize('title', ['Holiday party canceled',
                                   'Holiday camp: no camp due to snow'])
def test_a_holiday_event_that_is_off_still_leads(title):
    item = {'title': title, 'date': MONDAY}
    assert not scl.is_planned_day_off(item)
    assert scl.is_schedule_change(item)


def test_bare_closure_with_a_short_restating_line_uses_its_schools_holiday():
    """Lauren Freeman's Oct 9 letter: the subject was "Wildwood Schoolmates
    closed" ("No Schoolmates that day during the October service period.")
    beside "Wildwood: no school (Indigenous Peoples' Day)"."""
    bare = {'title': 'Wildwood Schoolmates closed', 'date': MONDAY,
            'description': 'No Schoolmates that day during the October '
                           'service period.', '_editorial_layer': 'must_know'}
    holiday = {'title': "Wildwood: no school (Indigenous Peoples' Day)",
               'date': MONDAY, 'child': 'Family',
               'location': 'Wildwood Elementary (Piedmont Unified)',
               'description': 'Wildwood Elementary (Piedmont Unified) is '
                              'closed.'}
    _assert_planned(bare, holiday, [bare, holiday])


@pytest.mark.parametrize('description', [
    'Closed because the gym floor is being refinished.',
    'Closing at noon.',
    'Reopens Wednesday.',
    'Sorry for the short notice.',
    'Closed for a gas leak inspection.',
    'Staff shortage.',
    'Closed. Families have been told.',
])
def test_a_detail_that_says_why_keeps_the_closure_news(description):
    bare = {'title': 'Wildwood Schoolmates closed', 'date': MONDAY,
            'description': description, '_editorial_layer': 'must_know'}
    holiday = {'title': "Wildwood: no school (Indigenous Peoples' Day)",
               'date': MONDAY}
    rows = [bare, holiday]
    assert not scl.is_planned_day_off(bare, rows)
    assert scl.subject_lead(rows, TODAY) == bare['title']


def test_no_school_for_the_institute_in_either_order_is_planned():
    """Oct 7 delivered: "Mitchell School: no school (Madison County
    Institute)" still led after the Oct 9 fix read only the other order."""
    item = {'title': 'Mitchell School: no school (Madison County Institute)',
            'date': MONDAY}
    assert scl.is_planned_day_off(item)
    assert not scl.is_schedule_change(item)
    assert scl.subject_lead([item], TODAY) == ''


def test_parent_teacher_check_ins_are_conferences():
    """Oct 8 delivered subject: "Sunnyside: Parent Teacher Check-Ins (no
    school)"."""
    item = {'title': 'Sunnyside: Parent Teacher Check-Ins (no school)',
            'date': MONDAY, 'time': '8:00 AM'}
    assert scl.is_planned_day_off(item)
    assert scl.is_planned_day_off_subject(item)
    assert not scl.is_schedule_change(item)
