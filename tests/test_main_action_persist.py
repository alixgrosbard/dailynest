"""V3 (audit 2026-05-29): the action-item persist/filter step must skip a
single failed add_action_item, NOT abort and ship the raw unfiltered parser
list.

The bug: the loop lived under one outer try/except. If add_action_item raised
on any item (most plausibly sqlite3.OperationalError 'database is locked'
under in-process scheduler write contention), the except fired, the
`parsed_data['action_items'] = filtered_actions` reassignment was skipped, and
the digest shipped the RAW parser output — items the parent had already marked
done/dismissed reappeared, and every action rendered with no 'mark done' link.
Mirrors the per-item try/except the events loop already uses.
"""
import os
import sys
import sqlite3

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import pytest

import main


class _FakeDB:
    """add_action_item raises on a 'BOOM' task; one task is pre-marked done."""

    def add_action_item(self, **kw):
        task = kw.get('task')
        if task == 'BOOM':
            raise sqlite3.OperationalError('database is locked')
        return f"id-{task}"

    def is_action_done(self, action_id):
        return action_id == 'id-DONE'

    def is_action_dismissed(self, action_id):
        return False


def test_single_failed_action_does_not_poison_whole_list():
    db = _FakeDB()
    parsed = {
        'action_items': [
            {'task': 'DONE'},   # already done -> excluded from digest
            {'task': 'BOOM'},   # add_action_item raises -> this item skipped only
            {'task': 'KEEP'},   # survives with a _done_url
        ],
        'items_to_bring': [],
    }
    main._persist_and_filter_action_items(db, parsed, 'u1', 'https://dailynest.io')
    tasks = [a['task'] for a in parsed['action_items']]
    assert tasks == ['KEEP'], f"expected only KEEP, got {tasks}"
    assert parsed['action_items'][0]['_done_url'] == 'https://dailynest.io/done/id-KEEP'


def test_failed_bring_item_does_not_poison_bring_list():
    db = _FakeDB()
    parsed = {
        'action_items': [],
        'items_to_bring': [
            {'item': 'water bottle'},
            {'item': 'BOOM'},     # raises -> skipped only
            {'item': 'lunch'},
        ],
    }
    main._persist_and_filter_action_items(db, parsed, 'u1', 'https://dailynest.io')
    items = [b['item'] for b in parsed['items_to_bring']]
    assert items == ['water bottle', 'lunch']
    for b in parsed['items_to_bring']:
        assert b['_done_url'].startswith('https://dailynest.io/done/')
