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


# -- Astra's second review: one proof for child, event and occurrence --------

def _receipt(body, subject='Re: RSVP for the Pre-K Welcome Picnic', **over):
    em = {
        'id': 'rcpt20', 'threadId': 't9', 'subject': subject,
        'sender': 'Teacher <teacher@ps87.org>', 'to': 'parent@example.com',
        'received_at': LATER_MS,
        'body': body + '\n\nOn Tue, Nov 3, Parent wrote:\n> Please RSVP.',
    }
    em.update(over)
    return em


def _morning_ask(**over):
    base = dict(body='Lucie is invited to the morning Welcome Picnic on '
                     'November 7. Please RSVP.')
    base.update(over)
    return _ask(**base)


# 1. The right parent's answer must be about THIS event and occurrence.

def test_reply_about_the_book_fair_does_not_answer_the_picnic_ask():
    assert len(_recover([_ask(), _reply(
        body='Lucie will come to the book fair.')])) == 1


def test_reply_about_the_picnic_still_answers_it():
    assert _recover([_ask(), _reply(
        body='Lucie will come to the Welcome Picnic.')]) == []
    assert _recover([_ask(), _reply(
        body='Lucie will come to the picnic!')]) == []


def test_reply_naming_the_wrong_part_of_day_keeps_the_ask():
    ask = _morning_ask()
    assert len(_recover([ask, _reply(
        body='Lucie will come to the afternoon Welcome Picnic.')])) == 1
    assert _recover([ask, _reply(
        body='Lucie will come to the morning Welcome Picnic.')]) == []


def test_reply_naming_a_clock_time_the_ask_does_not_give_keeps_the_ask():
    ask = _ask(body='Lucie is invited to the Welcome Picnic on November 7 '
                    'at 10:00 am. Please RSVP.')
    assert len(_recover([ask, _reply(
        body="We'll be at the picnic at 2 pm.")])) == 1
    assert _recover([ask, _reply(
        body="We'll be at the picnic at 10am.")]) == []
    # 10 am read as morning agrees with an ask that says "morning".
    assert _recover([_morning_ask(), _reply(
        body="We'll be at the picnic at 10am.")]) == []


def test_reply_naming_the_wrong_weekday_or_date_keeps_the_ask():
    ask = _ask()  # November 7, 2026 is a Saturday
    assert len(_recover([ask, _reply(
        body="We'll be there Sunday!")])) == 1
    assert len(_recover([ask, _reply(
        body="We'll be there on November 8!")])) == 1
    assert _recover([ask, _reply(body="We'll be there Saturday!")]) == []
    assert _recover([ask, _reply(body="We'll be there on Nov 7!")]) == []


def test_ask_offering_two_sessions_is_not_answered_by_a_bare_reply():
    ask = _ask(body='Lucie is invited to the Welcome Picnic on November 7: '
                    'morning session or afternoon session. Please RSVP.')
    assert len(_recover([ask, _reply(body="We'll be there!")])) == 1
    assert len(_recover([ask, _reply(body="We will come to the morning "
                                          'picnic.')])) == 1
    assert _recover([ask, _reply(
        body="We will come to the morning and afternoon picnic.")]) == []


def test_bare_reply_with_two_events_asked_in_one_thread_is_ambiguous():
    fair = _ask(id='ask-fair', subject='Book Fair', received_at=ASKED_MS,
                body='Lucie can shop at the Book Fair on November 9. '
                     'Please RSVP.')
    picnic = _ask()
    bare = _reply(body="We'll be there!")
    rows = _recover([picnic, fair, bare])
    assert len(rows) == 2
    # Naming the picnic answers the picnic and leaves the book fair.
    named = _recover([picnic, fair, _reply(
        body='Lucie will come to the picnic!')])
    assert len(named) == 1
    assert 'fair' in named[0]['task'].lower()


def test_two_showings_of_one_event_need_the_reply_to_name_the_showing():
    am = _ask(id='ask-am', subject='Welcome Picnic',
              body='Lucie is invited to the morning Welcome Picnic. '
                   'Please RSVP.')
    pm = _ask(id='ask-pm', subject='Welcome Picnic',
              body='Lucie is invited to the afternoon Welcome Picnic. '
                   'Please RSVP.')
    both = [am, pm]
    # Same title, so the second ask folds into the first by its own words;
    # what matters is that neither is silenced by a showing-less reply.
    assert len(_recover(both + [_reply(
        body='Lucie will come to the picnic!')])) >= 1


def test_repeated_reminder_of_the_same_ask_does_not_make_a_bare_reply_vague():
    reminder = _ask(id='ask-again', subject='Reminder: Pre-K Welcome Picnic',
                    received_at=ASKED_MS,
                    body='Reminder: please RSVP to the Welcome Picnic.')
    assert _recover([_ask(), reminder, _reply(body="We'll be there!")]) == []


# 2. A receipt for the sibling does not close this child's RSVP.

def test_receipt_for_the_sibling_does_not_close_this_childs_rsvp():
    sibling = _receipt('Thanks for your RSVP to the Welcome Picnic. '
                       'Jack is confirmed.')
    assert len(_recover([_ask(), sibling])) == 1


def test_receipt_for_this_child_still_closes_it():
    mine = _receipt('Thanks for your RSVP to the Welcome Picnic. '
                    'Lucie is confirmed.')
    assert _recover([_ask(), mine]) == []


def test_sibling_named_in_the_receipt_subject_does_not_close_it():
    sibling = _receipt('Thanks for your RSVP to the Welcome Picnic.',
                       subject="Jack is confirmed for the Welcome Picnic")
    assert len(_recover([_ask(), sibling])) == 1


def test_receipt_naming_both_children_closes_only_an_ask_covering_both():
    both_receipt = _receipt('Thanks for your RSVP to the Welcome Picnic. '
                            'Jack and Lucie are confirmed.')
    assert len(_recover([_ask(), both_receipt])) == 1
    both_ask = _ask(body='Jack and Lucie are invited to the Welcome Picnic '
                         'on November 7. Please RSVP.')
    assert _recover([both_ask, both_receipt]) == []
    one_receipt = _receipt('Thanks for your RSVP to the Welcome Picnic. '
                           'Lucie is confirmed.')
    assert len(_recover([both_ask, one_receipt])) == 1


def test_receipt_for_another_event_or_showing_does_not_close_it():
    fair = _receipt('Thanks for your RSVP to the Welcome Picnic. Lucie is '
                    'confirmed for the book fair too.')
    assert len(_recover([_ask(), fair])) == 1
    pm = _receipt('Thanks for your RSVP. Lucie is confirmed for the '
                  'afternoon Welcome Picnic.')
    assert len(_recover([_morning_ask(), pm])) == 1
    am = _receipt('Thanks for your RSVP. Lucie is confirmed for the '
                  'morning Welcome Picnic.')
    assert _recover([_morning_ask(), am]) == []


# 3. Speaker: only the right party's own words count for each route.

def test_parents_own_message_quoting_receipt_words_is_not_a_receipt():
    quoted = _reply(
        body='Is this right? "Thanks for your RSVP to the Welcome Picnic. '
             'Lucie is confirmed."')
    assert len(_recover([_ask(), quoted])) == 1
    plain = _reply(body='Thanks for your RSVP to the Welcome Picnic. '
                        'Lucie is confirmed.')
    assert len(_recover([_ask(), plain])) == 1


def test_a_receipt_from_a_recipient_of_the_ask_is_not_a_receipt():
    ask = _ask(to='parent@example.com, other@example.com')
    other = _receipt('Thanks for your RSVP to the Welcome Picnic. Lucie is '
                     'confirmed.', sender='Other <other@example.com>')
    assert len(_recover([ask, other])) == 1


def test_school_text_quoted_under_a_parent_reply_is_not_her_answer():
    ask = _ask(body='Lucie is invited to the Welcome Picnic on November 7. '
                    'Please RSVP. We hope to see you there!')
    marked = _reply(body='Quick question about parking first.')
    marked['body'] += '\n> We hope to see you there!'
    assert len(_recover([ask, marked])) == 1
    # Pasted under the reply with no quote marker at all.
    pasted = _reply(body='Parking info please.\nWe hope to see you there!')
    assert len(_recover([ask, pasted])) == 1
    # Her own words still count next to a pasted line.
    answered = _reply(body="We'll be there!\nWe hope to see you there!")
    assert _recover([ask, answered]) == []


def test_school_message_quoting_the_parents_yes_is_not_an_answer():
    school = _reply(sender='Teacher <teacher@ps87.org>',
                    body='Please RSVP by Friday.')
    school['body'] += "\n> Yes, we'll be there!"
    assert len(_recover([_ask(), school])) == 1
    inline = _reply(sender='Teacher <teacher@ps87.org>',
                    body="Great, see you there at the picnic!")
    assert len(_recover([_ask(), inline])) == 1
