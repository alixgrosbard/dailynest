"""Confirmation wording can agree without claiming shared email provenance."""
import copy

import pytest

import row_hygiene as rh
import oneshot_digest as od


def pair():
    return [{
        'task': 'Confirm Carlin’s ICN Chess payment and Monday dismissal plan',
        'description': 'Needed before chess begins tomorrow.',
        'child': 'Carlin', 'deadline': '2026-09-14',
    }, {
        'task': 'Confirm Carlin’s chess was paid and the dismissal plan',
        'description': 'Needs payment confirmed so the teacher can lock the dismissal plan.',
        'child': 'Carlin', 'deadline': '2026-09-14',
    }]


def twins(a, b):
    return rh.are_duplicates(a, b, 'action', ['Carlin', 'Sam'])


def test_payment_confirmation_pair_folds_without_inventing_a_source():
    a, b = pair()
    assert twins(a, b) and twins(b, a)
    parsed = {'events': [], 'action_items': [a, b]}
    od._one_brain_fold_paraphrase_twins(parsed, [{'name': 'Carlin'}])
    assert len(parsed['action_items']) == 1
    assert not any(parsed['action_items'][0].get(key) for key in (
        'gmail_id', 'source_email_id', 'source_subject', 'source_sender',
        'source_mailbox_user_id'))


@pytest.mark.parametrize('change', [
    {'child': 'Sam'}, {'child': 'Family'}, {'child': ''},
    {'deadline': '2026-09-15'}, {'deadline': ''},
    {'time': '4:00 PM'},
])
def test_requires_same_named_child_date_and_compatible_time(change):
    a, b = pair()
    a['time'] = '3:00 PM'
    b.update(change)
    assert not twins(a, b)


@pytest.mark.parametrize('left,right', [
    ('Confirm Carlin chess medical form payment', 'Confirm Carlin chess permission form was paid'),
    ('Confirm Carlin chess payment', 'Confirm Carlin robotics was paid'),
    ('Confirm Carlin chess deposit payment', 'Confirm Carlin chess balance was paid'),
    ('Confirm Carlin chess $20 payment', 'Confirm Carlin chess $25 was paid'),
    ('Confirm Carlin chess twenty dollars payment', 'Confirm Carlin chess thirty dollars was paid'),
    ('Confirm Carlin chess $20 payment', 'Confirm Carlin chess was paid'),
    ('Confirm Carlin chess payment for School A', 'Confirm Carlin piano was paid for School A'),
])
@pytest.mark.parametrize('same_clock', [False, True])
def test_keeps_distinct_forms_activities_and_amounts_even_at_same_clock(left, right, same_clock):
    a, b = pair()
    a['task'], b['task'] = left, right
    if same_clock:
        a['time'] = b['time'] = '3:00 PM'
    assert not twins(a, b)


@pytest.mark.parametrize('status', [
    'not', 'unpaid', 'pending', 'overdue', 'failed', 'refund', 'disputed',
    'declined', 'outstanding', 'partially', "hasn't", 'postponed',
])
@pytest.mark.parametrize('field', ['task', 'description'])
def test_keeps_negated_unsettled_or_changed_payment_requests(status, field):
    a, b = pair()
    b[field] += ' ' + status
    assert not twins(a, b)


@pytest.mark.parametrize('left,right', [
    ('Pay Carlin chess payment', 'Pay Carlin chess paid balance'),
    ('Confirm Carlin chess payment', 'Pay Carlin chess paid balance'),
    ('Carlin chess payment received', 'Carlin chess was paid'),
])
def test_does_not_normalize_pay_commands_or_assertions(left, right):
    a, b = pair()
    a['task'], b['task'] = left, right
    assert not twins(a, b)


def test_unrelated_confirmations_still_need_existing_word_overlap():
    a, b = pair()
    a['task'] = 'Confirm payment arrived safely through portal'
    b['task'] = 'Confirm paid yesterday using online account'
    assert not twins(a, b)


def test_different_sources_are_preserved_as_actual_metadata():
    a, b = pair()
    a['gmail_id'], b['gmail_id'] = 'message-a', 'message-b'
    before = copy.deepcopy([a, b])
    assert twins(a, b)
    assert [a, b] == before
