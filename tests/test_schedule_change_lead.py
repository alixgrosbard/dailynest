"""A cancellation or schedule change leads the letter.

Every row is from Jen Himmel's delivered letter of 2026-10-01 (Resend
HTML). She replied the same day: "I missed the update on Ari not having
after school. Anything canceled or changes in schedule need to be the
subject line of the daily email and most important thing in the briefing."
The subject led with a health form and the inbox preview with a class that
was happening; the canceled after-school sat second under Today.
"""

from datetime import date, datetime

import pytest

import schedule_change_lead as scl
from digest_sender import DigestSender


ASP_OFF = {
    'title': 'Horace Mann: no Thursday ASP', 'date': '2026-10-01',
    'child': 'Ari', 'location': 'Horace Mann School',
    'description': 'Lower Division Thursday Fall after-school will not '
                   'meet; next Thursday session is October 8.',
    '_editorial_layer': 'worth_knowing'}
VENUE_GONE = {
    'title': 'Soccer Stars: Jewish Center unavailable', 'date': '2026-10-04',
    'location': 'The Jewish Center',
    'description': "Location mix-up; space can't be used due to an event. "
                   'Daya offered Riverside Park @ 77th St. that week or '
                   'starting Sunday 10/11.'}
MULTI_SPORT = {
    'title': 'Private Multi Sport', 'date': '2026-10-01', 'time': '3:30 PM',
    'location': 'field at W. 74 Street',
    'description': 'Class confirmed; meet on the field at W. 74 Street.'}
CHALLAH = {'title': 'RSS: ECD PA Challah Table in the Sukkah',
           'date': '2026-10-02', 'time': '8:00 AM',
           'description': 'ECD parent association challah table.'}
SOCCER = {'title': 'Soccer Superstars: Sunday soccer', 'date': '2026-10-04',
          'time': '10:30 AM',
          'description': 'Private group class with Soccer Superstars; '
                         '$45 per kid.'}
HEALTH_FORM = {'task': 'Submit Isabel’s RSS health documents in Magnus',
               'deadline': '2026-10-01', 'child': 'Isabel',
               'description': 'RSS health forms are due in Magnus today.',
               '_editorial_layer': 'must_know'}
REPLY_DAYA = {'task': 'Reply to Daya on Sunday soccer',
              'deadline': '2026-10-04',
              'description': 'Choose Riverside Park at 77th St. on 10/4 or '
                             'start Sunday 10/11.'}

TODAY = date(2026, 10, 1)


@pytest.fixture(autouse=True)
def _on(monkeypatch):
    monkeypatch.delenv('SCHEDULE_CHANGE_FIRST', raising=False)


def _sender(hour=7):
    sender = DigestSender(gmail_client=None, base_url='https://dailynest.io',
                          database=None, user_id='u1')
    sender._v2_local_now_cache = datetime(2026, 10, 1, hour, 0)
    sender._evening_letter_active_cache = hour >= 15
    return sender


def _letter():
    return {
        '_one_brain_two_layer': True,
        'events': [dict(MULTI_SPORT), dict(ASP_OFF), dict(CHALLAH),
                   dict(SOCCER), dict(VENUE_GONE)],
        'action_items': [dict(HEALTH_FORM), dict(REPLY_DAYA)],
    }


def _titles(rows):
    return [item.get('title') or item.get('task') for _k, item in rows]


@pytest.mark.parametrize('item', [ASP_OFF, VENUE_GONE])
def test_her_changes_are_changes(item):
    assert scl.is_schedule_change(item)


@pytest.mark.parametrize('title', [
    'Hoops 101: practice canceled', 'Game postponed',
    'Swim moved to 5pm', 'Early dismissal', 'School closed for snow',
    'Soccer: new location', 'Picture day rescheduled',
    'No Hebrew school this week',
    # Real cancellations and surprise closures from Oct 5 letters.
    'FBC Cumming: No Awana this week', 'PYA Fall Baseball: no session',
    'Shelton MS Cross Country: no practice',
    'Soccer practice moved to 5pm', 'School closed due to weather',
    'Early dismissal today due to a water main break',
    # An activity that is off is a change even on a holiday.
    'Cross Country: no practice Columbus Day'])
def test_change_words(title):
    assert scl.is_schedule_change({'title': title, 'date': '2026-10-01'})


# Alix 2026-10-05: "You flagged Indigenous Peoples' Day school off as a
# change but it's always been on the schedule." Titles are from her Oct 5
# letters. A planned day off never leads.
PUBLISHED = {'_school_calendar': True, 'source': 'school_calendar',
             'description': 'Published school calendar'}


@pytest.mark.parametrize('item', [
    dict(PUBLISHED, title="Ethical Culture Fieldston School: Indigenous "
         "Peoples' Day \u2014 school closed",
         _school_calendar_kind='no_school'),
    dict(PUBLISHED, title='Pace Academy: Fall Break (no school)',
         _school_calendar_kind='no_school'),
    {'title': 'Holiday - schools closed',
     'description': 'Published school calendar'},
    {'title': 'CORE: Teacher planning day'},
    {'title': 'Holiday - schools closed'},
    {'title': 'Holiday: no school'},
    {'title': 'Manhasset Public Schools: Columbus Day \u2014 no school'},
    {'title': 'The Brownstone School: Fall Weekend, school closed'},
    dict(PUBLISHED, title='Allen-Stevenson: Founders Day - early dismissal',
         _school_calendar_kind='half_day'),
    {'title': 'Edgemont Elementary: Fall Break'},
    {'title': 'Professional development - no classes'},
    {'title': 'Lower School inservice - no school'},
    {'title': 'Parent-teacher conference day - early dismissal'},
    {'title': 'Yom Kippur - school closed'},
    {'title': 'Election Day (No School)'},
    {'title': 'Midwinter Recess - no school'},
])
def test_planned_days_off_never_lead(item):
    item = dict(item, date='2026-10-12')
    assert scl.is_planned_day_off(item)
    assert not scl.is_schedule_change(item)
    assert scl.subject_lead([item], date(2026, 10, 5)) == ''


@pytest.mark.parametrize('item', [
    {'title': "Indigenous Peoples' Day - school closed",
     'status': 'canceled'},
    {'title': 'Fall Break rescheduled to October 19'},
    {'title': 'Columbus Day - school closed due to a power outage'},
    {'title': 'Parent-teacher conferences moved to Thursday'},
    dict(PUBLISHED, title='School closed due to weather',
         _school_calendar_kind='no_school'),
])
def test_a_planned_day_that_changed_still_leads(item):
    item = dict(item, date='2026-10-12')
    assert not scl.is_planned_day_off(item)
    assert scl.is_schedule_change(item)


@pytest.mark.parametrize('item', [
    MULTI_SPORT, CHALLAH, SOCCER,
    {'title': 'Soccer: practice', 'description':
     'Cancellation policy: 24 hours notice.'},
    {'title': 'Ari: new classroom tour'},
    # Something that only happens during a break is not the break.
    {'title': 'Winter Break Camp'}, {'title': 'Holiday party'},
    {'title': 'Holiday concert'}, {'title': 'Break the fast'},
    {'title': 'Closed-toe shoes required'},
])
def test_ordinary_rows_are_not_changes(item):
    assert not scl.is_schedule_change(item)


def test_a_todo_is_never_the_change():
    assert not scl.is_schedule_change(
        {'task': 'Reply about the canceled game'}, 'action')


def test_published_calendar_day_off_is_planned():
    assert not scl.is_schedule_change(
        {'title': 'Rosh Hashanah', '_school_calendar_kind': 'no_school'})
    assert not scl.is_schedule_change(
        {'title': 'First day', '_school_calendar_kind': 'first_last_day'})


def test_planned_holiday_stays_in_its_day_group_and_not_the_subject():
    """Her Oct 5 letter: the Oct 12 closure was pulled to the top and led
    the subject. Now it stays where the date puts it."""
    data = _letter()
    data['events'] = [dict(MULTI_SPORT), dict(
        PUBLISHED, title="Ethical Culture Fieldston School: Indigenous "
        "Peoples' Day \u2014 school closed", date='2026-10-05',
        _school_calendar_kind='no_school')]
    sections = _sender()._one_brain_chronological_sections(data)
    assert not scl.is_heading(sections[0][0])
    assert "Indigenous Peoples' Day" not in _sender()._generate_subject_impl(
        data)
    every = [t for _h, rows in sections for t in _titles(rows)]
    assert any("Indigenous Peoples' Day" in t for t in every)


def test_a_closure_already_under_way_does_not_lead():
    """Alix 2026-10-02: a multi-day closure must not be the subject every
    day. It leads on its first day (now only for an UNPLANNED closure; a
    planned break never leads, 2026-10-05)."""
    data = _letter()
    data['events'] = [dict(MULTI_SPORT), {
        'title': 'Camp Aviv: closed due to flooding', 'date': '2026-09-28',
        'end_date': '2026-10-02',
        'description': 'Closed through October 2.'}]
    sections = _sender()._one_brain_chronological_sections(data)
    assert not scl.is_heading(sections[0][0])
    assert _sender()._generate_subject_impl(data) != (
        'DailyNest: Camp Aviv: closed due to flooding')


@pytest.mark.parametrize('start', ['2026-10-01', '2026-10-05'])
def test_an_unplanned_closure_leads_on_its_first_day(start):
    data = _letter()
    data['events'] = [dict(MULTI_SPORT), {
        'title': 'School closed due to flooding', 'date': start,
        'end_date': '2026-10-16'}]
    sections = _sender()._one_brain_chronological_sections(data)
    assert sections[0][0] == 'Schedule change'
    assert _sender()._generate_subject_impl(data) == (
        'DailyNest: School closed due to flooding')


@pytest.mark.parametrize('start', ['2026-10-01', '2026-10-05'])
def test_a_planned_break_never_leads(start):
    data = _letter()
    data['events'] = [dict(MULTI_SPORT), {
        'title': 'Winter Break - no school', 'date': start,
        'end_date': '2026-10-16'}]
    sections = _sender()._one_brain_chronological_sections(data)
    assert not scl.is_heading(sections[0][0])
    assert 'Winter Break' not in _sender()._generate_subject_impl(data)


def test_a_closure_written_one_row_a_day_leads_once():
    data = _letter()
    data['events'] = [dict(MULTI_SPORT)] + [
        {'title': 'School closed due to flooding', 'date': d}
        for d in ('2026-09-30', '2026-10-01', '2026-10-02')]
    sections = _sender()._one_brain_chronological_sections(data)
    assert not scl.is_heading(sections[0][0])
    assert 'flooding' not in _sender()._generate_subject_impl(data)
    data['events'] = [dict(MULTI_SPORT)] + [
        {'title': 'School closed due to flooding', 'date': d}
        for d in ('2026-10-02', '2026-10-05', '2026-10-06')]
    sections = _sender()._one_brain_chronological_sections(data)
    assert sections[0][0] == 'Schedule change'
    assert [i['date'] for _k, i in sections[0][1]] == ['2026-10-02']


def test_writer_status_counts():
    assert scl.is_schedule_change(
        {'title': 'Chess club', 'status': 'canceled'})


def test_subject_leads_with_the_canceled_after_school():
    subject = _sender()._generate_subject_impl(_letter())
    assert subject == 'DailyNest: Horace Mann: no Thursday ASP'


def test_change_section_is_first_and_soonest_first():
    sections = _sender()._one_brain_chronological_sections(_letter())
    assert sections[0][0] == 'Schedule changes'
    assert _titles(sections[0][1]) == [
        'Horace Mann: no Thursday ASP',
        'Soccer Stars: Jewish Center unavailable']
    today = dict(sections)['Today']
    assert 'Horace Mann: no Thursday ASP' not in _titles(today)
    # Printed once.
    every = [t for _h, rows in sections for t in _titles(rows)]
    assert every.count('Horace Mann: no Thursday ASP') == 1


def test_html_puts_the_change_first_and_in_the_preview():
    sender = _sender()
    html = sender._generate_html_v2_one_brain(_letter(), 10)
    first_heading = html.index('dn-section-heading')
    assert 'Schedule changes' in html[first_heading:first_heading + 400]
    assert html.index('no Thursday ASP') < html.index('Private Multi Sport')
    preview = html.split('opacity:0;">', 1)[1].split('</div>', 1)[0]
    assert 'no Thursday ASP' in preview
    assert html.count('dn-row-title">Horace Mann: no Thursday ASP') == 1
    assert html.count('<!--dn-row-->') == 7


def test_text_twin_puts_the_change_first():
    text = _sender()._generate_text_one_brain(_letter())
    assert text.index('SCHEDULE CHANGES') < text.index('TODAY')
    assert text.index('no Thursday ASP') < text.index('Private Multi Sport')
    assert text.count('Horace Mann: no Thursday ASP') == 1


def test_one_change_reads_singular():
    data = _letter()
    data['events'] = [e for e in data['events']
                      if e['title'] != VENUE_GONE['title']]
    sections = _sender()._one_brain_chronological_sections(data)
    assert sections[0][0] == 'Schedule change'


def test_a_change_more_than_a_week_out_stays_on_its_day():
    data = _letter()
    data['events'] = [dict(MULTI_SPORT),
                      {'title': 'Book fair postponed', 'date': '2026-10-20'}]
    sections = _sender()._one_brain_chronological_sections(data)
    assert not scl.is_heading(sections[0][0])
    assert _sender()._generate_subject_impl(data) != (
        'DailyNest: Book fair postponed')


def test_no_change_letter_is_unchanged(monkeypatch):
    data = _letter()
    data['events'] = [dict(MULTI_SPORT), dict(CHALLAH), dict(SOCCER)]
    on = _sender()._generate_text_one_brain(data)
    monkeypatch.setenv('SCHEDULE_CHANGE_FIRST', '0')
    off = _sender()._generate_text_one_brain(data)
    assert on == off


def test_kill_switch_restores_old_subject_and_order(monkeypatch):
    monkeypatch.setenv('SCHEDULE_CHANGE_FIRST', '0')
    assert _sender()._generate_subject_impl(_letter()) == (
        'DailyNest: Submit Isabel’s RSS health documents in Magnus')
    sections = _sender()._one_brain_chronological_sections(_letter())
    assert sections[0][0] == 'Today'


def test_evening_letter_skips_a_finished_all_day_change():
    lead = scl.subject_lead([ASP_OFF, VENUE_GONE], TODAY, skip_today=True)
    assert lead == 'Soccer Stars: Jewish Center unavailable'
