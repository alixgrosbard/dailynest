"""An empty letter is a search failure, not a fact (founder 2026-09-03).

skreismann's 5pm letter on Sept 3 mailed with zero rows ("Your daily
briefing", 456 emails read). Founder: "It shouldn't be the customer gets
no letter, it means we must find something. With school starting it's
impossible any user has nothing." So an empty one-brain letter takes the
family's saved open rows, and if it is still empty it is held, never
mailed blank.
"""
import os
import sys
from unittest.mock import MagicMock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import oneshot_digest as od

TODAY = '2026-09-03'
KIDS = [{'name': 'Maya'}]


def _empty():
    return {'summary': '', 'events': [], 'action_items': [],
            'schedule_changes': [], 'items_to_bring': [], 'coming_up': []}


def test_empty_letter_takes_every_open_row_from_the_store():
    open_actions = [
        {'task': "Return Maya's health form", 'deadline': '2026-09-10',
         'child_name': 'Maya', 'source_subject': 'Health forms due',
         'source_email_id': 'g1'},
        {'task': 'Pay the August tuition bill', 'deadline': '2026-08-01',
         'child_name': 'Maya'},  # already past: stays out
        {'task': 'RSVP for curriculum night', 'deadline': None,
         'child_name': ''},  # undated open ask: comes in
        # Founder: "I don't want junk to-dos." These never ride in.
        {'task': 'Update Healthy Paws payment method to avoid policy cancellation',
         'deadline': None, 'child_name': ''},
        {'task': 'Book Dec 31 SBH noon commuter flight SXM and send e-tickets',
         'deadline': '2026-09-20', 'child_name': ''},
        {'task': 'Complete remaining Capital One Venture card payment',
         'deadline': None, 'child_name': ''},
    ]
    open_events = [
        {'title': 'Soccer practice', 'start_time': '2026-09-08 16:00',
         'child_name': 'Maya', 'location': 'Field 2'},
        {'title': 'Old picnic', 'start_time': '2026-08-20', 'child_name': 'Maya'},
        {'title': 'No date at all', 'start_time': '', 'child_name': 'Maya'},
    ]
    parsed = od.fill_empty_letter_from_store(
        _empty(), open_actions, open_events, children=KIDS, today_iso=TODAY)
    assert [a['task'] for a in parsed['action_items']] == [
        "Return Maya's health form", 'RSVP for curriculum night']
    assert parsed['action_items'][0]['deadline'] == '2026-09-10'
    assert parsed['action_items'][0]['_empty_fill'] is True
    assert [e['title'] for e in parsed['events']] == ['Soccer practice']
    assert parsed['events'][0]['date'] == '2026-09-08'
    assert parsed['events'][0]['time'] == '16:00'
    assert parsed['events'][0]['child'] == 'Maya'
    assert parsed['_empty_fill'] == {'actions': 2, 'events': 1}
    assert od.letter_has_any_row(parsed)


def test_a_letter_with_one_row_is_left_alone():
    parsed = _empty()
    parsed['events'] = [{'title': 'Picture day', 'date': '2026-09-09',
                         'child': 'Maya'}]
    out = od.fill_empty_letter_from_store(
        parsed, [{'task': 'Pay tuition', 'deadline': '2026-09-20'}], [],
        children=KIDS, today_iso=TODAY)
    assert len(out['action_items']) == 0
    assert '_empty_fill' not in out
    out = od.hold_if_still_empty(out, user_email='a@b.c')
    assert 'error' not in out


def test_still_empty_letter_is_held_not_mailed():
    parsed = od.fill_empty_letter_from_store(
        _empty(), [], [], children=KIDS, today_iso=TODAY)
    assert not od.letter_has_any_row(parsed)
    parsed = od.hold_if_still_empty(parsed, user_email='a@b.c')
    assert parsed['_empty_hold'] is True
    assert parsed['error'] == od.EMPTY_LETTER_HOLD_ERROR
    assert 'never mailed' in parsed['error']


def _graded_db(open_actions=None, open_events=None):
    db = MagicMock()
    db.get_user.return_value = {
        'id': 'u1', 'email': 'parent@example.com', 'display_name': 'Pat Parent'}
    db.get_user_children.return_value = KIDS
    db.get_open_action_items.return_value = list(open_actions or [])
    db.get_week_ahead_events.return_value = list(open_events or [])
    return db


def test_an_empty_graded_first_letter_still_uses_the_store(monkeypatch):
    """The dual trial ships through parsed=, which must not bypass rescue."""
    monkeypatch.setenv('ONESHOT_ONE_BRAIN_TWO_LAYER', '1')
    monkeypatch.delenv('ONESHOT_ONE_BRAIN_TWO_LAYER_ACCOUNTS', raising=False)
    db = _graded_db(open_events=[{
        'title': 'Soccer practice', 'start_time': '2026-09-08 16:00',
        'child_name': 'Maya', 'location': 'Field 2',
    }])
    import json
    from types import SimpleNamespace
    prompts = []
    def respond(_client, **kwargs):
        prompts.append(kwargs['messages'][0]['content'])
        return SimpleNamespace(content=[SimpleNamespace(type='text', text=json.dumps({
            'events': [{'title': 'Soccer practice', 'date': '2026-09-08',
                        'time': '16:00', 'child': 'Maya'}],
            'action_items': []}))], usage=None)
    monkeypatch.setattr(od, '_messages_create', respond)
    monkeypatch.setattr(od, '_log_oneshot_call', lambda *a, **k: None)

    out = od.run_oneshot_digest(
        db, 'u1', parsed=_empty(), persist=False, as_of=TODAY,
        school_retry_may1_emails=[])

    assert [row['title'] for row in out['events']] == ['Soccer practice']
    assert out['_stored_recovery'] == 'reviewed'
    assert 'Soccer practice' in prompts[0]
    assert '_empty_fill' not in out
    assert 'error' not in out


def test_an_empty_graded_first_letter_with_no_real_row_fails_closed(
        monkeypatch):
    monkeypatch.setenv('ONESHOT_ONE_BRAIN_TWO_LAYER', '1')
    monkeypatch.delenv('ONESHOT_ONE_BRAIN_TWO_LAYER_ACCOUNTS', raising=False)

    out = od.run_oneshot_digest(
        _graded_db(), 'u1', parsed=_empty(), persist=False, as_of=TODAY,
        school_retry_may1_emails=[])

    assert out['_empty_hold'] is True
    assert out['error'] == od.EMPTY_LETTER_HOLD_ERROR


def test_live_path_hold_returns_before_finalize_or_persist(monkeypatch):
    monkeypatch.setenv('ONESHOT_ONE_BRAIN_TWO_LAYER', '1')
    monkeypatch.delenv('ONESHOT_ONE_BRAIN_TWO_LAYER_ACCOUNTS', raising=False)
    monkeypatch.setattr(
        od, 'finalize_one_brain_letter',
        lambda *_a, **_k: (_ for _ in ()).throw(
            AssertionError('empty letter reached finalization')))
    monkeypatch.setattr(
        od, 'persist_one_brain_letter',
        lambda *_a, **_k: (_ for _ in ()).throw(
            AssertionError('empty letter reached persistence')))

    out = od.run_oneshot_digest(
        _graded_db(), 'u1', parsed=_empty(), persist=True, as_of=TODAY,
        school_retry_may1_emails=[])

    assert out['_empty_hold'] is True
    assert out['error'] == od.EMPTY_LETTER_HOLD_ERROR
