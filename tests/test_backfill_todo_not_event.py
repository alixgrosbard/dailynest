"""BACKFILL_TODO_NOT_EVENT (2026-08-04, WRONG_DATE fix Cause A).

scripts/backfill_pending_events_from_child_history.py writes pending_events
rows DIRECTLY from child_history, bypassing date_provenance.py entirely (that
guard only runs inside the live parse pipeline). An orphan row with no
recoverable source_sender has nothing to ground a dated EVENT against, so
minting one is the fabricated-date shape the founder reported.

Flag OFF (default, unset): decide_orphan_route always returns 'event' —
byte-identical to the pre-fix script, regardless of source_sender.

Flag ON:
  - has a source_sender -> still 'event' (unchanged).
  - no source_sender, title reads as a to-do (imperative verb, reusing
    todo_promotion.carries_parent_action) -> 'action_item', written to
    action_items via db.add_action_item, never pending_events.
  - no source_sender, can't confidently tell -> 'skip', nothing created.
"""
import os
import sqlite3
import sys
import uuid

import pytest

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_SCRIPTS_DIR = os.path.join(_REPO_ROOT, 'scripts')
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

from backfill_pending_events_from_child_history import (  # noqa: E402
    backfill,
    decide_orphan_route,
    find_orphans,
    orphan_action_kwargs,
    todo_not_event_enabled,
)


def _mk_user(db, email=None):
    email = email or f"parent-{uuid.uuid4().hex[:8]}@example.com"
    return db.create_user(email, 'g-' + uuid.uuid4().hex[:8], 'Parent')


def _insert_history(db, user_id, title, item_date, child_name='Jack',
                    source_email_id='', source_sender='', source_subject='',
                    item_type='event', memory_type='durable'):
    with db._connection() as conn:
        conn.execute(
            """INSERT INTO child_history
               (id, user_id, child_name, item_type, title, detail,
                item_date, source_email_id, source_sender, source_subject,
                memory_type)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (str(uuid.uuid4()), user_id, child_name, item_type, title, '',
             item_date, source_email_id, source_sender, source_subject,
             memory_type))
        conn.commit()


def _pending_rows(db, user_id):
    with db._connection() as conn:
        conn.row_factory = sqlite3.Row
        return [dict(r) for r in conn.execute(
            "SELECT * FROM pending_events WHERE user_id = ?",
            (user_id,)).fetchall()]


def _action_rows(db, user_id):
    with db._connection() as conn:
        conn.row_factory = sqlite3.Row
        return [dict(r) for r in conn.execute(
            "SELECT * FROM action_items WHERE user_id = ?",
            (user_id,)).fetchall()]


def _run_backfill(db, user_id):
    orphans = find_orphans(db, '2026-05-01', only_user_id=user_id)
    backfill(db, orphans, apply=True)
    return orphans


# ---- the flag reader ----

def test_flag_default_off(monkeypatch):
    monkeypatch.delenv('BACKFILL_TODO_NOT_EVENT', raising=False)
    assert todo_not_event_enabled() is False


def test_flag_on_values(monkeypatch):
    for v in ('1', 'true', 'yes', 'on', 'ON', 'True'):
        monkeypatch.setenv('BACKFILL_TODO_NOT_EVENT', v)
        assert todo_not_event_enabled() is True


# ---- decide_orphan_route: pure unit tests ----

def test_route_is_always_event_when_flag_off(monkeypatch):
    monkeypatch.delenv('BACKFILL_TODO_NOT_EVENT', raising=False)
    assert decide_orphan_route(
        {'title': 'Return the health form', 'source_sender': ''}) == 'event'
    assert decide_orphan_route(
        {'title': 'One More Day of Camp', 'source_sender': 'x@school.org'}) == 'event'


def test_route_stays_event_with_source_sender_when_flag_on(monkeypatch):
    monkeypatch.setenv('BACKFILL_TODO_NOT_EVENT', '1')
    assert decide_orphan_route(
        {'title': 'Return the health form',
         'source_sender': 'teacher@school.org'}) == 'event'


def test_route_is_action_item_when_no_sender_and_reads_as_todo(monkeypatch):
    monkeypatch.setenv('BACKFILL_TODO_NOT_EVENT', '1')
    assert decide_orphan_route(
        {'title': 'Return the health form', 'source_sender': ''}) == 'action_item'
    assert decide_orphan_route(
        {'title': 'Submit the permission slip',
         'source_sender': None}) == 'action_item'


def test_route_is_skip_when_no_sender_and_ambiguous(monkeypatch):
    monkeypatch.setenv('BACKFILL_TODO_NOT_EVENT', '1')
    # "One More Day of Camp" is an occurrence, not an instruction -- no
    # imperative verb, so carries_parent_action() reads False.
    assert decide_orphan_route(
        {'title': 'One More Day of Camp at Ramapo',
         'source_sender': ''}) == 'skip'


# ---- orphan_action_kwargs mapping ----

def test_orphan_action_kwargs_maps_deadline_and_task():
    o = {'title': 'Return the health form', 'item_date': '2026-08-10',
         'user_id': 'uid-1', 'child_name': 'Jack',
         'source_email_id': 'g-1', 'source_subject': 'Reminder'}
    kw = orphan_action_kwargs(o)
    assert kw['task'] == 'Return the health form'
    assert kw['deadline'] == '2026-08-10'
    assert kw['user_id'] == 'uid-1'
    assert kw['child_name'] == 'Jack'
    assert kw['item_type'] == 'action'


def test_orphan_action_kwargs_none_without_item_date():
    assert orphan_action_kwargs({'title': 'x', 'user_id': 'uid-1'}) is None


# ---- integration: backfill() end to end through find_orphans ----

class TestBackfillRouting:

    def test_flag_off_still_mints_event_with_no_sender(self, temp_db, monkeypatch):
        monkeypatch.delenv('BACKFILL_TODO_NOT_EVENT', raising=False)
        uid = _mk_user(temp_db)
        _insert_history(
            temp_db, uid, 'Return the health form', '2026-08-10',
            source_email_id='gmail-orphan-1', source_sender='', source_subject='')
        _run_backfill(temp_db, uid)
        assert len(_pending_rows(temp_db, uid)) == 1
        assert len(_action_rows(temp_db, uid)) == 0

    def test_flag_on_no_sender_todo_title_becomes_action_item(
            self, temp_db, monkeypatch):
        monkeypatch.setenv('BACKFILL_TODO_NOT_EVENT', '1')
        uid = _mk_user(temp_db)
        _insert_history(
            temp_db, uid, 'Return the health form', '2026-08-10',
            source_email_id='gmail-orphan-2', source_sender='', source_subject='')
        _run_backfill(temp_db, uid)
        assert len(_pending_rows(temp_db, uid)) == 0
        actions = _action_rows(temp_db, uid)
        assert len(actions) == 1
        assert actions[0]['task'] == 'Return the health form'
        assert actions[0]['deadline'][:10] == '2026-08-10'

    def test_flag_on_no_sender_ambiguous_title_creates_nothing(
            self, temp_db, monkeypatch):
        monkeypatch.setenv('BACKFILL_TODO_NOT_EVENT', '1')
        uid = _mk_user(temp_db)
        _insert_history(
            temp_db, uid, 'One More Day of Camp at Ramapo', '2026-10-04',
            source_email_id='gmail-orphan-3', source_sender='', source_subject='')
        _run_backfill(temp_db, uid)
        assert len(_pending_rows(temp_db, uid)) == 0
        assert len(_action_rows(temp_db, uid)) == 0

    def test_flag_on_with_sender_still_mints_event(self, temp_db, monkeypatch):
        monkeypatch.setenv('BACKFILL_TODO_NOT_EVENT', '1')
        uid = _mk_user(temp_db)
        _insert_history(
            temp_db, uid, 'Field Day', '2026-08-10',
            source_email_id='gmail-orphan-4',
            source_sender='teacher@school.org', source_subject='Field Day info')
        _run_backfill(temp_db, uid)
        rows = _pending_rows(temp_db, uid)
        assert len(rows) == 1
        assert rows[0]['title'] == 'Field Day'
        assert len(_action_rows(temp_db, uid)) == 0
