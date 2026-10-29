"""RSVP rules in the older (non one-brain) processing mode.

PR 704 made the one-brain writer keep an RSVP with no stated due date
undated and leave out a to-do the parent already answered. This file pins
the same promise for the older mode: `_normalize_parsed(one_brain=False)`
no longer copies an event's day onto an RSVP, and `recover_rsvp_asks` does
not re-add an RSVP that a later message in the window shows was answered.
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

# 2026-11-03 10:00 and 2026-11-04 10:00 UTC, Gmail's receipt clock.
ASKED_MS = '1793700000000'
LATER_MS = '1793786400000'


def _ask(**over):
    em = {
        'id': 'ask1', 'threadId': 't1',
        'subject': 'Pre-K Welcome Picnic',
        'sender': 'Teacher <teacher@ps87.org>',
        'to': 'parent@example.com',
        'received_at': ASKED_MS,
        'body': 'Lucie is invited to the Welcome Picnic on November 7. '
                'Please RSVP.',
    }
    em.update(over)
    return em


FAMILY = ['parent@example.com']


def _recover(emails, family=FAMILY):
    out = oneshot_digest.recover_rsvp_asks(
        {'events': [], 'action_items': []}, emails, CHILDREN, family)
    return [a for a in out['action_items']
            if 'rsvp' in (a.get('task') or '').lower()]


# -- undated RSVP stays undated -------------------------------------------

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


def test_reply_and_respond_asks_stay_undated_too():
    data = {
        'events': [{'title': 'Welcome Picnic', 'date': '2026-11-07',
                    'child': 'Lucie'}],
        'action_items': [{'task': 'Reply to the Welcome Picnic invite',
                          'child': 'Lucie'},
                         {'task': 'Respond to the Welcome Picnic host',
                          'child': 'Lucie'}],
    }
    out = oneshot_digest._normalize_parsed(data, CHILDREN)
    assert [a['deadline'] for a in out['action_items']] == [None, None]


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
    rows = _recover([_ask()])
    assert len(rows) == 1
    assert rows[0]['deadline'] is None
    assert rows[0]['child'] == 'Lucie'


# -- a later confirmation stops recovery ------------------------------------

def test_later_receipt_for_same_event_stops_recovery():
    receipt = {
        'id': 'rcpt1', 'threadId': 't9',
        'subject': 'Thanks for your RSVP to the Welcome Picnic',
        'sender': 'Teacher <teacher@ps87.org>', 'to': 'parent@example.com',
        'received_at': LATER_MS,
        'body': 'Thanks for your RSVP. See you at the Welcome Picnic.',
    }
    assert _recover([_ask(), receipt]) == []


def test_later_registration_confirmation_stops_recovery():
    receipt = {
        'id': 'rcpt2', 'threadId': 't9',
        'subject': 'Welcome Picnic confirmation',
        'sender': 'Teacher <teacher@ps87.org>', 'to': 'parent@example.com',
        'received_at': LATER_MS,
        'body': "Player: Lucie. You have successfully registered for the Welcome Picnic.",
    }
    assert _recover([_ask(), receipt]) == []


def test_parents_own_later_reply_in_the_thread_stops_recovery():
    reply = {
        'id': 'reply1', 'threadId': 't1',
        'subject': 'Re: Pre-K Welcome Picnic',
        'sender': 'Parent <parent@example.com>',
        'to': 'teacher@ps87.org',
        'received_at': LATER_MS,
        'body': "Yes, we'll be there!\n\nOn Tue, Nov 3, Teacher wrote:\n"
                '> Please RSVP.',
    }
    assert _recover([_ask(), reply]) == []


def test_receipt_older_than_the_ask_does_not_stop_recovery():
    old = {
        'id': 'rcpt3', 'threadId': 't9',
        'subject': 'Thanks for your RSVP to the Welcome Picnic',
        'sender': 'Teacher <teacher@ps87.org>', 'to': 'parent@example.com',
        'received_at': '1793000000000',
        'body': 'Thanks for your RSVP. See you at the Welcome Picnic.',
    }
    assert len(_recover([_ask(), old])) == 1


def test_ask_with_no_date_or_clock_keeps_old_recovery():
    ask = _ask()
    ask.pop('received_at')
    receipt = {
        'id': 'rcpt4', 'threadId': 't9',
        'subject': 'Thanks for your RSVP to the Welcome Picnic',
        'sender': 'Teacher <teacher@ps87.org>', 'to': 'parent@example.com',
        'received_at': LATER_MS,
        'body': 'Thanks for your RSVP. See you at the Welcome Picnic.',
    }
    assert len(_recover([ask, receipt])) == 1


# -- unrelated confirmations do not stop it ---------------------------------

def test_receipt_for_a_different_event_does_not_stop_recovery():
    other = {
        'id': 'rcpt5', 'threadId': 't9',
        'subject': 'Thanks for your RSVP to the Science Fair',
        'sender': 'Teacher <teacher@ps87.org>', 'to': 'parent@example.com',
        'received_at': LATER_MS,
        'body': 'Thanks for your RSVP. See you at the Science Fair.',
    }
    assert len(_recover([_ask(), other])) == 1


def test_a_hedging_reply_does_not_stop_recovery():
    reply = {
        'id': 'reply2', 'threadId': 't1',
        'subject': 'Re: Pre-K Welcome Picnic',
        'sender': 'Parent <parent@example.com>',
        'to': 'teacher@ps87.org',
        'received_at': LATER_MS,
        'body': "Not sure yet, I'll check and let you know.",
    }
    assert len(_recover([_ask(), reply])) == 1


# -- fee and form asks survive ----------------------------------------------

def test_answered_rsvp_never_removes_a_fee_or_form_ask():
    receipt = {
        'id': 'rcpt6', 'threadId': 't9',
        'subject': 'Thanks for your RSVP to the Welcome Picnic',
        'sender': 'Teacher <teacher@ps87.org>', 'to': 'parent@example.com',
        'received_at': LATER_MS,
        'body': 'Thanks for your RSVP. See you at the Welcome Picnic.',
    }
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
    out = oneshot_digest.recover_rsvp_asks(parsed, [_ask(), receipt],
                                           CHILDREN, FAMILY)
    tasks = [a['task'] for a in out['action_items']]
    assert 'Pay the $20 picnic fee' in tasks
    assert 'Return the picnic permission form' in tasks
    assert not any('rsvp' in t.lower() for t in tasks)
    assert out['events'][0]['title'] == 'Welcome Picnic'


# -- Astra's review: wrong parent, wrong child, receipt re-ask, "cannot" ------

def _reply(sender='Parent <parent@example.com>', body="Yes, we'll be there!",
           **over):
    em = {
        'id': 'reply9', 'threadId': 't1',
        'subject': 'Re: Pre-K Welcome Picnic',
        'sender': sender, 'to': 'teacher@ps87.org',
        'received_at': LATER_MS,
        'body': body + '\n\nOn Tue, Nov 3, Teacher wrote:\n> Please RSVP.',
    }
    em.update(over)
    return em


def test_other_parent_on_the_invitation_does_not_answer_for_this_family():
    ask = _ask(to='parent@example.com, anotherparent@example.com')
    other = _reply(sender='Other Parent <anotherparent@example.com>')
    assert len(_recover([ask, other])) == 1


def test_household_partner_reply_still_answers():
    ask = _ask(to='parent@example.com, partner@example.com')
    partner = _reply(sender='Partner <partner@example.com>')
    assert _recover(
        [ask, partner], ['parent@example.com', 'partner@example.com']) == []


def test_reply_proof_needs_a_known_household_address():
    assert len(_recover([_ask(), _reply()], family=None)) == 1
    assert len(_recover([_ask(), _reply()], family=[])) == 1


def test_household_addresses_come_from_owner_and_household_members():
    class FakeDb:
        def _household_user_ids(self, uid):
            return 'hh1', ['u1', 'u2']

        def get_user(self, uid):
            return {'u1': {'email': 'Parent@Example.com'},
                    'u2': {'email': 'partner@example.com'}}.get(uid)

    got = oneshot_digest._family_addresses_of(
        {'id': 'u1', 'email': 'Parent@Example.com'}, db=FakeDb(),
        user_id='u1')
    assert got == {'parent@example.com', 'partner@example.com'}
    assert oneshot_digest._family_addresses_of(
        {'email': 'parent@example.com'}) == {'parent@example.com'}


def test_another_childs_name_in_the_reply_does_not_answer():
    assert len(_recover([_ask(), _reply(body='Jack will come!')])) == 1


def test_same_childs_name_in_the_reply_answers():
    assert _recover([_ask(), _reply(body='Lucie will come!')]) == []


def test_reply_naming_only_one_of_two_kids_keeps_a_two_kid_ask():
    both = _ask(body='Jack and Lucie are invited to the Welcome Picnic. '
                     'Please RSVP.')
    rows = _recover([both, _reply(body='Jack will come!')])
    assert len(rows) == 1
    assert _recover([both, _reply(body="We'll be there!")]) == []


def test_receipt_body_under_a_reply_subject_does_not_mint_a_new_rsvp():
    receipt = _ask(
        id='rcpt7', threadId='t9',
        subject='Re: RSVP for the Pre-K Welcome Picnic',
        body='Thanks for your RSVP to the Welcome Picnic. Lucie is '
             'confirmed.\n\nOn Tue, Nov 3, Parent wrote:\n> Please RSVP.')
    assert _recover([receipt]) == []


def test_genuine_fresh_ask_in_a_reply_thread_still_mints():
    fresh = _ask(
        id='ask2', threadId='t1',
        subject='Re: RSVP for the Pre-K Welcome Picnic',
        body='Lucie is invited to the Welcome Picnic. Please RSVP by '
             'Friday.\n\nOn Tue, Nov 3, Parent wrote:\n> Is it open?')
    assert len(_recover([fresh])) == 1


def test_we_cannot_attend_answers_the_ask():
    assert _recover([_ask(), _reply(body='We cannot attend, sorry.')]) == []
    assert _recover([_ask(), _reply(
        body='We regretfully decline.')]) == []


def test_conditional_or_hedged_decline_keeps_the_ask():
    for body in ('We might not be able to attend.',
                 'If we can, we will come; otherwise we cannot attend.',
                 "We'll let you know if we cannot attend."):
        assert len(_recover([_ask(), _reply(body=body)])) == 1, body
