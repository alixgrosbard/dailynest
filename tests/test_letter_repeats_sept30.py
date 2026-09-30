"""Repeats graded off the letters delivered 2026-09-30 at 7am ET (Resend HTML).

Fall Break printed four times in one letter (the multi-day row, then the
same day again under Today, for each of two schools). Noa's party printed
at 10:30 and at 3:30, and the 10:30 row said 3:30 had been confirmed.
The subject named Fall Break as if it were Sept 30 when the break is Oct 12.
"""
from datetime import datetime

import row_hygiene as rh
from digest_sender import DigestSender


def test_a_single_day_inside_the_break_does_not_print_again():
    span = {'title': 'Fall Break - no school', 'date': '2026-09-28',
            'end_date': '2026-10-02', 'child': 'Carter',
            'location': 'First Baptist Cumming Weekday Preschool'}
    day = {'title': 'FBCWP: Fall Break - no school', 'date': '2026-09-30',
           'location': 'First Baptist Cumming Weekday Preschool',
           'description': 'No school through October 2.'}
    other_school = {'title': 'Whitlow Elementary: Fall break - no school',
                    'date': '2026-09-30', 'child': 'Quinn',
                    'location': 'Whitlow Elementary'}
    kept, dropped = rh.drop_days_inside_span(
        [span, day, other_school], ['Carter', 'Quinn'])
    assert day not in kept
    assert span in kept
    assert other_school in kept
    assert dropped[0][0] is day


def test_a_grade_specific_day_stays_beside_the_whole_school_break():
    span = {'title': 'Fall Break - no school', 'date': '2026-10-12',
            'end_date': '2026-10-13', 'child': 'Family',
            'location': 'Heritage Preparatory School'}
    grade = {'title': 'Heritage: 2nd grade Fall Break (no school)',
             'date': '2026-10-12', 'child': 'Alex',
             'location': 'Heritage Preparatory School'}
    kept, dropped = rh.drop_days_inside_span([span, grade], ['Alex'])
    assert not dropped
    assert grade in kept and span in kept


def test_a_timed_slot_inside_the_break_stays():
    span = {'title': 'Packer: Fall Conferences', 'date': '2026-10-22',
            'end_date': '2026-10-23', 'location': 'Packer'}
    slot = {'title': 'Packer: Fall conference with Anne Montero',
            'date': '2026-10-22', 'time': '9:00 AM', 'child': 'Mila',
            'location': 'Packer'}
    kept, dropped = rh.drop_days_inside_span([span, slot], ['Mila'])
    assert not dropped
    assert slot in kept


def test_the_old_party_time_drops_when_the_row_says_it_was_replaced():
    early = {'title': "ColorPop Workshop: Noa's weekday party",
             'date': '2026-10-16', 'time': '10:30 AM', 'child': 'Noa',
             'description': 'Blake confirmed a 3:30 start rather than 10:30.'}
    late = {'title': "ColorPop Workshop: Noa's party",
            'date': '2026-10-16', 'time': '3:30 PM', 'child': 'Noa',
            'description': 'Private 1.5-hour weekday party.'}
    kept, dropped = rh.drop_corrected_clocks([early, late], ['Noa'])
    assert early not in kept
    assert late in kept
    assert dropped[0][1] is late


def test_two_real_times_for_two_sessions_stay():
    morning = {'title': 'Soccer practice', 'date': '2026-10-04',
               'time': '10:30 AM', 'child': 'Noa'}
    afternoon = {'title': 'Soccer practice', 'date': '2026-10-04',
                 'time': '3:30 PM', 'child': 'Noa'}
    kept, dropped = rh.drop_corrected_clocks([morning, afternoon], ['Noa'])
    assert not dropped
    assert len(kept) == 2


def test_makeup_and_make_up_are_one_game():
    a = {'title': 'Attleboro Youth Soccer: make-up game',
         'date': '2026-10-06', 'time': '5:15 PM'}
    b = {'title': 'AYS Soccer: makeup game',
         'date': '2026-10-06', 'time': '5:15 PM'}
    assert rh.are_duplicates(a, b, 'event')


def test_the_same_closure_under_two_names_is_one_row():
    a = {'title': 'New England Dance Academy: closed', 'date': '2026-10-12'}
    b = {'title': 'NEDA: closed', 'date': '2026-10-12'}
    assert rh.are_duplicates(a, b, 'event')


def test_subject_names_the_break_day_when_it_is_not_today():
    sender = DigestSender(
        gmail_client=None, base_url='https://dailynest.io',
        database=None, user_id=None)
    sender._v2_local_now_cache = datetime(2026, 9, 30, 7, 0)
    parsed = {
        '_one_brain_two_layer': True,
        'events': [{
            'title': 'Edgemont Elementary: Fall Break',
            'date': '2026-10-12', 'end_date': '2026-10-16',
            '_editorial_layer': 'must_know',
        }],
        'action_items': [],
    }
    assert sender._generate_subject(parsed) == (
        'DailyNest: Edgemont Elementary: Fall Break, Oct 12')


def test_subject_leaves_today_unnamed():
    sender = DigestSender(
        gmail_client=None, base_url='https://dailynest.io',
        database=None, user_id=None)
    sender._v2_local_now_cache = datetime(2026, 9, 30, 7, 0)
    parsed = {
        '_one_brain_two_layer': True,
        'events': [{
            'title': 'Gymnastics', 'date': '2026-09-30',
            '_editorial_layer': 'must_know',
        }],
        'action_items': [],
    }
    assert sender._generate_subject(parsed) == 'DailyNest: Gymnastics'
