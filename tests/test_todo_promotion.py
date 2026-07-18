"""S4b — surface important dated to-dos AS events.

Founder direction (2026-06-07): "we don't currently show to-dos, I want to
prioritize important things as events." The v2 digest renders events, not
action items, so an important dated to-do (e.g. "Return the Take-Home Folder by
Monday") is invisible today. Promote it to an event on its deadline date so it
shows — while leaving genuinely optional/undated to-dos alone.

Rules:
  - dated (has a deadline) AND not low-urgency -> add a matching event.
  - undated -> not promoted (nowhere to place it).
  - low-urgency -> not promoted (don't clutter with optional items).
  - deduped against existing events (title+date).
  - carries kid attribution + source metadata; high urgency -> priority event.
  - the original action_item is left in place (it's invisible anyway).
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from todo_promotion import promote_dated_todos_to_events

import pytest


@pytest.fixture(autouse=True)
def _legacy_promotion_path(monkeypatch):
    """These tests pin the PRE-surface promotion behavior, which since the
    2026-07-19 fleet ramp only runs under the TODO_SURFACE=0 kill switch
    (the documented rollback path). Keep them: they guard the rollback."""
    monkeypatch.setenv('TODO_SURFACE', '0')


def _data(actions, events=None):
    return {'events': list(events or []), 'action_items': list(actions)}


def test_dated_important_todo_becomes_event():
    d = _data([{'task': 'Return the Take-Home Folder', 'deadline': '2026-06-08',
                'urgency': 'medium', 'child': 'Jack', 'gmail_id': 'm1'}])
    n = promote_dated_todos_to_events(d)
    assert n == 1
    ev = d['events'][0]
    assert ev['title'] == 'Return the Take-Home Folder'
    assert ev['date'] == '2026-06-08'
    assert ev['child'] == 'Jack'
    assert ev['_promoted_from_todo'] is True
    # original to-do left in place
    assert len(d['action_items']) == 1


def test_undated_todo_not_promoted():
    d = _data([{'task': 'Find a safe place for the math packet', 'deadline': None,
                'urgency': 'low'}])
    assert promote_dated_todos_to_events(d) == 0
    assert d['events'] == []


def test_low_urgency_dated_todo_not_promoted():
    d = _data([{'task': 'Optional: browse the book fair', 'deadline': '2026-06-10',
                'urgency': 'low'}])
    assert promote_dated_todos_to_events(d) == 0
    assert d['events'] == []


def test_unspecified_urgency_dated_todo_is_promoted():
    """Surface-broadly choice: a dated to-do with no explicit urgency still
    promotes (only an explicit 'low' is held back)."""
    d = _data([{'task': 'Send the permission slip', 'deadline': '2026-06-09'}])
    assert promote_dated_todos_to_events(d) == 1


def test_medium_and_high_promote():
    d = _data([
        {'task': 'Send a reusable bag', 'deadline': '2026-06-08', 'urgency': 'medium'},
        {'task': 'Submit medical form', 'deadline': '2026-06-15', 'urgency': 'high'},
    ])
    assert promote_dated_todos_to_events(d) == 2


def test_dedup_against_existing_event():
    d = _data(
        actions=[{'task': 'Picture Day', 'deadline': '2026-06-12', 'urgency': 'high'}],
        events=[{'title': 'Picture Day', 'date': '2026-06-12'}],
    )
    assert promote_dated_todos_to_events(d) == 0
    assert len(d['events']) == 1


def test_high_urgency_sets_priority_and_carries_source():
    d = _data([{'task': 'Submit medical form', 'deadline': '2026-06-15',
                'urgency': 'high', 'child': 'Lucie', 'gmail_id': 'g9',
                'source_sender': 'nurse@camp.org', 'thread_id': 't9',
                '_extracted_via': 'completeness_pass'}])
    promote_dated_todos_to_events(d)
    ev = d['events'][0]
    assert ev['priority'] is True
    assert ev['source_sender'] == 'nurse@camp.org'
    assert ev['thread_id'] == 't9'
    # verifier protection carries through so the resolved deadline isn't re-dropped
    assert ev['_extracted_via'] == 'completeness_pass'


def test_two_todos_same_date_different_tasks_both_promote():
    d = _data([
        {'task': 'Bring a reusable bag', 'deadline': '2026-06-08', 'urgency': 'medium'},
        {'task': 'Return the folder', 'deadline': '2026-06-08', 'urgency': 'medium'},
    ])
    assert promote_dated_todos_to_events(d) == 2
    assert {e['title'] for e in d['events']} == {'Bring a reusable bag', 'Return the folder'}


def test_empty_and_missing_keys_safe():
    assert promote_dated_todos_to_events({}) == 0
    assert promote_dated_todos_to_events({'action_items': []}) == 0
