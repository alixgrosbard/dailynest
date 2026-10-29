"""RSVP rule in the older (non one-brain) processing mode.

PR 704 made the one-brain writer keep an RSVP with no stated due date
undated. This file pins the same promise for the older mode: an RSVP with no
stated day stays undated (it no longer borrows its event's day), a real
stated deadline survives, and a recovered RSVP carries no deadline. The older
mode does not try to guess that an RSVP was already answered: showing one
the parent already sent is cheaper than losing one she has not.
Offline: no Gmail, no model.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import oneshot_digest

CHILDREN = [
    {'name': 'Jack', 'nicknames': [], 'school': 'PS 87', 'grade': '1st',
     'camp': '', 'activities': []},
    {'name': 'Lucie', 'nicknames': [], 'school': 'PS 87', 'grade': 'Pre-K',
     'camp': '', 'activities': []},
]


def _ask():
    return {
        'id': 'ask1', 'threadId': 't1',
        'subject': 'Pre-K Welcome Picnic',
        'sender': 'Teacher <teacher@ps87.org>',
        'to': 'parent@example.com',
        'body': 'Lucie is invited to the Welcome Picnic on November 7. '
                'Please RSVP.',
    }


def _recover(emails, parsed=None):
    out = oneshot_digest.recover_rsvp_asks(
        parsed or {'events': [], 'action_items': []}, emails, CHILDREN)
    return out


def test_undated_rsvp_stays_undated_and_event_keeps_its_date():
    data = {
        'events': [{'title': 'Welcome Picnic', 'date': '2026-11-07',
                    'child': 'Lucie'}],
        'action_items': [{'task': 'RSVP to the Welcome Picnic',
                          'child': 'Lucie'}],
    }
    out = oneshot_digest._normalize_parsed(data, CHILDREN)
    assert out['action_items'][0]['deadline'] is None
    assert out['events'][0]['date'] == '2026-11-07'


def test_a_stated_rsvp_deadline_survives():
    data = {
        'events': [{'title': 'Welcome Picnic', 'date': '2026-11-07',
                    'child': 'Lucie'}],
        'action_items': [{'task': 'RSVP to the Welcome Picnic',
                          'deadline': '2026-11-04', 'child': 'Lucie'}],
    }
    out = oneshot_digest._normalize_parsed(data, CHILDREN)
    assert out['action_items'][0]['deadline'] == '2026-11-04'
    assert out['events'][0]['date'] == '2026-11-07'


def test_recovered_rsvp_carries_no_deadline():
    rows = [a for a in _recover([_ask()])['action_items']
            if 'rsvp' in (a.get('task') or '').lower()]
    assert len(rows) == 1
    assert rows[0]['deadline'] is None
    assert rows[0]['child'] == 'Lucie'


def test_recovery_keeps_fee_and_form_asks():
    parsed = {
        'events': [{'title': 'Welcome Picnic', 'date': '2026-11-07',
                    'child': 'Lucie'}],
        'action_items': [
            {'task': 'Pay the $20 picnic fee', 'child': 'Lucie',
             'deadline': None},
            {'task': 'Return the picnic permission form', 'child': 'Lucie',
             'deadline': None},
        ],
    }
    out = _recover([_ask()], parsed)
    tasks = [a['task'] for a in out['action_items']]
    assert 'Pay the $20 picnic fee' in tasks
    assert 'Return the picnic permission form' in tasks
    assert out['events'][0]['title'] == 'Welcome Picnic'
