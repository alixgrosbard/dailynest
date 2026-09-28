"""The letter must not feel like extra work.

Every case is a row from Ashley Deitch's delivered letters, 2026-09-26 to
2026-09-28 (Resend HTML). She cancelled on 2026-09-28 with no reason
given; the letter had 18 open to-dos, several of them standing rules, and
five classroom to-dos filed under an Oct 8 curriculum night because both
said "Room 301".
"""

from datetime import date, timedelta

import pytest

import event_context as ec
import oneshot_digest as od
import standing_guidance as sg


STANDING = [
    ('Send Cody to school in sneakers', 'Wear sneakers to Room 301.'),
    ('Leave bikes and dogs off WSSL fields',
     'Standing WSSL field rule: no bikes or dogs.'),
    ('Send athletes with footwear, sunscreen, and a water bottle',
     'Required gear for WSSL sessions.'),
    ('Have Rodeph Sholom School ID ready for entry and pickup',
     'Bring school ID for campus entry and pickup.'),
    ('Tell WSSL coaches if Oliver will miss a week',
     'Notify coaches in advance of any missed week.'),
    ('Practice Room 301 self-help skills at home',
     'Keep practicing classroom self-help skills at home.'),
    ('Email Room 301 teachers and Marco about schedule changes',
     'Tell teachers and Marco when the schedule changes.'),
    ('Send Cody to school in sneakers on Tuesdays', ''),
]

REAL = [
    ("Confirm Oliver's Fastbreak birthday slot and pay the $750 deposit", ''),
    ("Reply to Kristin Jamgotchian with Cody's evaluation intake packet", ''),
    ('Send Tania intake info and confirm the February 11 appointment', ''),
    ("Download TeamSnap ONE and join Oliver's B6-D team", ''),
    ('Check InLeague for the WSSL B6 schedule change',
     'Review the minor B6 schedule change in InLeague.'),
    ('Subscribe to the Rodeph Sholom portal',
     'Subscribe so Room 301 notices come through the portal.'),
    ('Schedule flu vaccines through the Uptown Pediatrics portal', ''),
    ('Send Room 301 a change of clothing',
     'Send a spare change of clothing to class.'),
    ('Send Room 301 a family photo', 'Send a family photo to class.'),
    ('Bring a small stuffy for Room 301 rest time',
     'Bring a small stuffy for rest time.'),
    ('Stay for the first Rising Runners session',
     'Stay for the first Thursday session.'),
    ('Send Eddie in athletic shoes for Green Chimneys', ''),
    # A named day is one occurrence, not a standing rule.
    ('Tell Ms. Lee if Jack will be absent Friday', ''),
]


@pytest.mark.parametrize('task,desc', STANDING)
def test_standing_rule_is_not_a_todo(task, desc):
    assert sg.is_standing_guidance(task, desc)


@pytest.mark.parametrize('task,desc', REAL)
def test_real_todo_stays(task, desc):
    assert not sg.is_standing_guidance(task, desc)


def test_a_dated_row_is_never_a_standing_rule():
    assert not sg.is_standing_guidance(
        'Send Cody to school in sneakers', '', deadline='2026-10-02')


def _parsed():
    return {
        'events': [{'title': 'CPSE appointment', 'date': '2026-09-29'}],
        'action_items': [
            {'task': t, 'description': d, 'deadline': None}
            for t, d in STANDING + REAL],
    }


def test_floor_hides_only_standing_rules_and_stores_them(monkeypatch):
    monkeypatch.delenv('STANDING_GUIDANCE_FLOOR', raising=False)
    parsed = od._one_brain_apply_standing_rule_floor(_parsed())
    hidden = {a['task'] for a in parsed['action_items']
              if a.get('_check_hidden')}
    assert hidden == {t for t, _ in STANDING}
    assert all(a.get('_check_cls') == 'standing_rule'
               for a in parsed['action_items'] if a.get('_check_hidden'))
    assert 'standing_rule' in od._ONE_BRAIN_FLOOR_CLASSES
    assert len(parsed['_one_brain_hidden']) == len(STANDING)


def test_floor_off_changes_nothing(monkeypatch):
    monkeypatch.setenv('STANDING_GUIDANCE_FLOOR', '0')
    parsed = od._one_brain_apply_standing_rule_floor(_parsed())
    assert not any(a.get('_check_hidden') for a in parsed['action_items'])
    assert not parsed.get('_one_brain_hidden')


def test_floor_never_empties_a_letter(monkeypatch):
    monkeypatch.delenv('STANDING_GUIDANCE_FLOOR', raising=False)
    parsed = {'events': [], 'action_items': [
        {'task': 'Send Cody to school in sneakers', 'deadline': None}]}
    parsed = od._one_brain_apply_standing_rule_floor(parsed)
    assert not parsed['action_items'][0].get('_check_hidden')


# --- a room number is who a to-do is for, not what it is about -----------

CURRICULUM_NIGHT = {'title': 'Rodeph Sholom Room 301: Curriculum Night',
                    'date': '2026-10-08', 'child': 'Cody'}
KIDS = ['Cody', 'Oliver', 'Teddy']


@pytest.mark.parametrize('task', [
    'Send Room 301 a change of clothing',
    'Send Room 301 a family photo',
    'Bring a small stuffy for Room 301 rest time',
    'Practice Room 301 self-help skills at home',
    'Email Room 301 teachers and Marco about schedule changes',
])
def test_room_number_alone_does_not_nest(task):
    assert ec._named_event_target(
        {'task': task, 'child': 'Cody'}, [dict(CURRICULUM_NIGHT)],
        KIDS, ['Rodeph Sholom']) is None


def test_a_todo_about_the_event_still_nests():
    target = ec._named_event_target(
        {'task': 'RSVP for Room 301 Curriculum Night', 'child': 'Cody'},
        [dict(CURRICULUM_NIGHT)], KIDS, ['Rodeph Sholom'])
    assert target is not None


# --- an undated to-do stops riding after two weeks ------------------------

def _row(task, created, deadline=None):
    return {'task': task, 'deadline': deadline,
            'created_at': created.isoformat() + ' 12:00:00'}


def test_old_undated_todo_is_not_carried(monkeypatch):
    monkeypatch.delenv('UNDATED_TODO_FRESH_DAYS', raising=False)
    today = date(2026, 9, 28)
    rows = [
        _row('Review Oliver art book proof', today - timedelta(days=23)),
        _row('Confirm call time with Isabelle', today - timedelta(days=3)),
        _row('Pay deposit', today - timedelta(days=40),
             deadline='2026-10-01'),
        {'task': 'No clock on this row', 'deadline': None},
    ]
    kept = {r['task'] for r in od.remember_fresh_actions(rows, '2026-09-28')}
    assert kept == {'Confirm call time with Isabelle', 'Pay deposit',
                    'No clock on this row'}


def test_fresh_window_kill_switch(monkeypatch):
    monkeypatch.setenv('UNDATED_TODO_FRESH_DAYS', '0')
    today = date(2026, 9, 28)
    rows = [_row('Old', today - timedelta(days=25))]
    assert od.remember_fresh_actions(rows, '2026-09-28') == rows
