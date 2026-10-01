"""A to-do nests under an event by its words only when they share what
the row is ABOUT, not just who it is for.

Alix's letter, 2026-09-27: "Send Pre-K weekly update to class by Sunday"
(due that day) was tucked under the "Pre-K Class Parent Meeting" on
Oct 19 because both said "Pre-K" and "class", and the meeting was pulled
up to the top of Today. The agenda for that same meeting still nests.
"""
import event_context as ec

KIDS = ['Lucie', 'Jack']
ORGS = ['Ethical Culture Fieldston School']
MEETING = {'title': 'Ethical Culture Fieldston School: Pre-K Class Parent Meeting',
           'date': '2026-10-19', 'child': ''}
WEEKLY = {'task': 'Send Pre-K weekly update to class by Sunday',
          'deadline': '2026-09-27', 'child': ''}
AGENDA = {'task': 'Email Erik a Pre-K class-parent agenda at least 2 days '
                  'before the meeting', 'deadline': '2026-10-17', 'child': ''}


def test_sharing_only_grade_and_class_words_does_not_nest():
    assert ec._named_event_target(WEEKLY, [MEETING], KIDS, ORGS) is None


def test_the_meetings_own_agenda_still_nests():
    assert ec._named_event_target(AGENDA, [MEETING], KIDS, ORGS) is MEETING


def test_meeting_is_not_pulled_up_to_today_by_the_weekly_update():
    events, standalone = ec.build_context_rows(
        [MEETING], [WEEKLY, AGENDA], lambda row: True, KIDS, ORGS)
    meeting = events[0]
    assert [a['task'] for a in meeting['_context_actions']] == [AGENDA['task']]
    assert meeting['_context_display_date'] == '2026-10-17'
    assert [a['task'] for a in standalone] == [WEEKLY['task']]


def test_named_trip_still_owns_its_gear_to_do():
    trip = {'title': 'Green Chimneys field trip', 'date': '2026-09-24',
            'child': 'Eddie'}
    shoes = {'task': 'Send Eddie in athletic shoes for Green Chimneys',
             'deadline': '2026-09-24', 'child': 'Eddie'}
    assert ec._named_event_target(shoes, [trip], ['Eddie'], []) is trip


# Karyn's letter, 2026-09-30: a shared school's initials or a shared place
# is not what a to-do is about.

def test_a_shared_place_does_not_nest():
    trip = {'title': 'PS 87: St. Agnes Library field trip',
            'date': '2026-10-06', 'child': ''}
    holds = {'task': "Pick up kids' holds at St. Agnes Library",
             'deadline': '2026-10-01', 'child': ''}
    assert ec._named_event_target(holds, [trip]) is None


def test_shared_program_initials_and_grade_do_not_nest():
    science = {'title': 'SNP 2nd Grade Young Scientists',
               'date': '2026-10-09', 'child': ''}
    intro = {'task': 'Introduce yourself to SNP 2nd grade families',
             'deadline': '', 'child': ''}
    assert ec._named_event_target(intro, [science]) is None


def test_to_do_that_names_the_event_still_nests():
    night = {'title': 'ECFS: 2L Open School Night', 'date': '2026-10-01',
             'child': ''}
    deck = {'task': "Watch for Liz's 2L slide deck for Open School Night",
            'deadline': '', 'child': ''}
    assert ec._named_event_target(deck, [night]) is night
