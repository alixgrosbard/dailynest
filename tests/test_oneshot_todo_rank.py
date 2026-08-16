"""ONESHOT_TODO_RANK_ENABLED — pick the short To do list, drop event echoes.

Betty Jones 2.0 shadow 2026-08-16: 16 calendar rows + 17 to-dos, Gmail
clipped. Several to-dos just restated events already above them
("check Veracross for soccer placement" under "Soccer Placement
Practice"). Real homework (pay Fusion $1,950, submit health packets)
must stay.
"""
import copy
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import oneshot_digest

FLAG = 'ONESHOT_TODO_RANK_ENABLED'


@pytest.fixture
def flag_off(monkeypatch):
    monkeypatch.delenv(FLAG, raising=False)


@pytest.fixture
def flag_on(monkeypatch):
    monkeypatch.setenv(FLAG, '1')


def _betty_parsed():
    return {
        'events': [
            {'title': 'OWSC Competitive Season: Team Practices Can Begin',
             'date': '2026-08-17', 'child': 'Mary'},
            {'title': 'Breck MS Girls Soccer Placement Practice',
             'date': '2026-09-02', 'child': 'Mary'},
            {'title': 'Breck School First Day of School 2026–27',
             'date': '2026-08-31', 'child': 'Family'},
            {'title': 'Disney World, Kona Cafe Lunch',
             'date': '2026-10-13', 'child': 'Family'},
        ],
        'action_items': [
            {'task': 'Check Veracross for Mary\'s MS Girls Soccer team placement',
             'deadline': None, 'child': 'Mary'},
            {'task': 'Check Veracross for Mary\'s MS Girls Soccer practice and game schedule',
             'deadline': None, 'child': 'Mary'},
            {'task': 'Monitor Veracross for John\'s soccer practice and game schedule updates',
             'deadline': None, 'child': 'John'},
            {'task': 'Download the Sports Engine app for roster and scheduling',
             'deadline': None, 'child': 'Family'},
            {'task': 'Submit Mary\'s overdue Breck health enrollment packet',
             'deadline': None, 'child': 'Mary', 'urgency': 'high'},
            {'task': 'Submit John\'s overdue Breck health enrollment packet',
             'deadline': None, 'child': 'John', 'urgency': 'high'},
            {'task': 'Pay remaining $1,950 balance to Fusion Soccer Club for Mary\'s competitive team',
             'deadline': None, 'child': 'Mary', 'urgency': 'high'},
            {'task': 'Watch Breck School carline safety video',
             'deadline': None, 'child': 'Family'},
            {'task': 'Select seats for Disney World flights on Fly Delta',
             'deadline': None, 'child': 'Family'},
            {'task': 'Complete IQHealth registration for Mary at Southdale Pediatrics',
             'deadline': None, 'child': 'Mary'},
        ],
    }


def test_flag_off_keeps_model_then_conserved_order(flag_off):
    parsed = {
        'events': [{'title': 'Breck MS Girls Soccer Placement Practice'}],
        'action_items': (
            [{'task': f'Watch item {i}', 'deadline': None} for i in range(8)]
        ),
    }
    out = oneshot_digest._cap_action_items(copy.deepcopy(parsed))
    tasks = [a['task'] for a in out['action_items']]
    assert tasks == [f'Watch item {i}' for i in range(5)]


def test_flag_unset_equals_explicit_zero(flag_off):
    parsed = _betty_parsed()
    a = oneshot_digest._cap_action_items(copy.deepcopy(parsed))
    os.environ[FLAG] = '0'
    try:
        b = oneshot_digest._cap_action_items(copy.deepcopy(parsed))
    finally:
        os.environ.pop(FLAG, None)
    assert [x['task'] for x in a['action_items']] == [
        x['task'] for x in b['action_items']]


def test_betty_echoes_drop_payments_and_health_stay(flag_on):
    out = oneshot_digest._cap_action_items(_betty_parsed())
    tasks = [a['task'] for a in out['action_items']]
    joined = ' '.join(tasks).lower()
    assert 'veracross' not in joined
    assert any('1,950' in t or '$1,950' in t for t in tasks)
    assert any('health enrollment' in t.lower() for t in tasks)
    assert not any('placement' in t.lower() and 'check' in t.lower()
                   for t in tasks)


def test_pay_is_not_an_echo_of_soccer_practice(flag_on):
    parsed = {
        'events': [
            {'title': 'OWSC Competitive Season: Team Practices Can Begin'},
        ],
        'action_items': [
            {'task': 'Pay remaining $1,950 balance to Fusion Soccer Club',
             'deadline': None},
        ],
    }
    out = oneshot_digest._cap_action_items(parsed)
    assert len(out['action_items']) == 1
    assert '1,950' in out['action_items'][0]['task']


def test_submit_health_form_is_not_an_echo_of_first_day(flag_on):
    parsed = {
        'events': [
            {'title': 'Breck School First Day of School 2026–27'},
        ],
        'action_items': [
            {'task': "Submit Mary's overdue Breck health enrollment packet",
             'deadline': None},
        ],
    }
    out = oneshot_digest._cap_action_items(parsed)
    assert len(out['action_items']) == 1


def test_rank_puts_money_ahead_of_watch_the_video(flag_on):
    parsed = {
        'events': [],
        'action_items': [
            {'task': 'Watch Breck School carline safety video',
             'deadline': None},
            {'task': 'Download the Sports Engine app', 'deadline': None},
            {'task': 'Pay remaining $1,950 balance to Fusion Soccer Club',
             'deadline': None, 'urgency': 'high'},
            {'task': 'Submit the overdue health packet', 'deadline': None,
             'urgency': 'high'},
            {'task': 'Complete IQHealth registration for Mary',
             'deadline': None},
            {'task': 'Select seats for Disney World flights',
             'deadline': None},
        ],
    }
    out = oneshot_digest._cap_action_items(parsed)
    tasks = [a['task'] for a in out['action_items']]
    assert len(tasks) == 5
    assert tasks[0].startswith('Pay remaining')
    assert any('health packet' in t.lower() for t in tasks)
    assert any('IQHealth' in t for t in tasks)
    assert 'Watch Breck School carline safety video' not in tasks


def test_complete_selby_restatement_still_drops(flag_on):
    """'Complete' is a keep-verb so pay/forms survive, but a near-copy
    of the event title is still an echo."""
    parsed = {
        'events': [{'title': 'Selby bus contract'}],
        'action_items': [
            {'task': 'Complete Selby bus contract', 'deadline': None},
            {'task': 'Pay remaining $1,950 balance to Fusion Soccer Club',
             'deadline': None},
        ],
    }
    out = oneshot_digest._cap_action_items(parsed)
    tasks = [a['task'] for a in out['action_items']]
    assert tasks == [
        'Pay remaining $1,950 balance to Fusion Soccer Club']


def test_travel_outranks_the_carline_video(flag_on):
    parsed = {
        'events': [{'title': 'Disney World, Kona Cafe Lunch'}],
        'action_items': [
            {'task': 'Watch Breck School carline safety video',
             'deadline': None},
            {'task': 'Select seats for Disney World flights on Fly Delta',
             'deadline': None},
            {'task': 'Pay remaining $1,950 balance to Fusion Soccer Club',
             'deadline': None},
            {'task': 'Submit the overdue health packet', 'deadline': None},
            {'task': 'Complete IQHealth registration for Mary',
             'deadline': None},
            {'task': 'Download the Sports Engine app', 'deadline': None},
        ],
    }
    out = oneshot_digest._cap_action_items(parsed)
    tasks = [a['task'] for a in out['action_items']]
    assert len(tasks) == 5
    assert tasks[0].startswith('Pay remaining')
    assert any('Select seats' in t for t in tasks)
    assert 'Watch Breck School carline safety video' not in tasks


def test_dated_homework_still_survives_the_undated_cap(flag_on):
    parsed = {
        'events': [],
        'action_items': (
            [{'task': 'Reply to Shana about a playdate',
              'deadline': '2026-08-21'}]
            + [{'task': f'Watch item {i}', 'deadline': None}
               for i in range(8)]
        ),
    }
    out = oneshot_digest._cap_action_items(parsed)
    tasks = [a['task'] for a in out['action_items']]
    assert 'Reply to Shana about a playdate' in tasks
    undated = [a for a in out['action_items'] if not a.get('deadline')]
    assert len(undated) == 5


def test_prompt_rule_only_when_flag_on(flag_off, monkeypatch):
    monkeypatch.delenv('CONFLICT_HEADSUP_ENABLED', raising=False)
    monkeypatch.delenv('SCHOOL_CALENDAR_SPINE', raising=False)
    off = oneshot_digest._extra_prompt_rules('alixgrosbard@gmail.com')
    assert 'Veracross' not in off
    monkeypatch.setenv(FLAG, '1')
    on = oneshot_digest._extra_prompt_rules('alixgrosbard@gmail.com')
    assert 'Veracross' in on
    assert 'money and medical first' in on.lower() or 'Money and' in on


def test_flag_registered_once():
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        'web_server.py')
    with open(path) as f:
        text = f.read()
    needle = "('ONESHOT_TODO_RANK_ENABLED', 'bool', None)"
    assert text.count(needle) == 1
