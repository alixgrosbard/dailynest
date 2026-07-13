"""TODO_HYGIENE + the shared 'On your list' membership helper (founder-ordered
2026-07-12, items 7, 8, 9). ONE env flag (TODO_HYGIENE_ENABLED) gates the two
todo_hygiene rules; item 8 (admin-residue veto) lives in the membership helper.

Coverage:
  - Flag OFF -> every hygiene rule is a no-op (byte-identical).
  - Item 7 past-event expiry: a party whose linked event passed expires; a
    future party stays; an absolute past date in the task text expires; an
    absolute future date stays.
  - Item 8 admin-residue veto: 'accept required policies' vetoed; 'pay $55 fee'
    survives; 'accept policies by Friday' survives.
  - Item 9 event-derivable fold: a theme-day 'pack outfit' folds when a future
    theme-day event exists; 'pack Epipen for camp' does NOT fold.
  - The shared on_your_list_member helper agrees across the three call sites
    (render filter, durable re-load, done-page count) — imported and called
    from each context.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest

import todo_hygiene as th
from todo_promotion import on_your_list_member, admin_residue_veto


# ---------------------------------------------------------------------------
# Stub DB: enough surface for the read-only lookups + the recoverable hide.
# ---------------------------------------------------------------------------
class _StubConn:
    def __init__(self, rows):
        self._rows = rows

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def cursor(self):
        return self

    def execute(self, *a, **k):
        return self

    def fetchall(self):
        return list(self._rows)

    # row_factory setter no-op
    row_factory = None


class _StubDB:
    def __init__(self, pending_rows=None):
        # pending_rows: list of dicts already shaped like sqlite Row -> dict.
        self._pending = pending_rows or []
        self.hidden = []  # (user_id, item_id, reason)

    def _connection(self):
        # sqlite3.Row wrapping is bypassed: our stub cursor returns dicts, and
        # the module does dict(r) which on a dict is identity.
        return _StubConn(self._pending)

    def mark_action_hidden(self, user_id, item_id, reason):
        self.hidden.append((user_id, item_id, reason))
        return True


UID = 'u-1'


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    monkeypatch.delenv('TODO_HYGIENE_ENABLED', raising=False)
    yield


def _on(monkeypatch):
    monkeypatch.setenv('TODO_HYGIENE_ENABLED', '1')


# ===========================================================================
# Flag off = no-op everywhere
# ===========================================================================
def test_flag_off_pipeline_is_noop(monkeypatch):
    monkeypatch.delenv('TODO_HYGIENE_ENABLED', raising=False)
    db = _StubDB()
    pd = {'action_items': [
        {'item_id': 'a1', 'task': 'RSVP for a party that was June 1',
         'parent_actionable': '1'},
    ]}
    before = list(pd['action_items'])
    th.apply_todo_hygiene(db, UID, pd)
    assert pd['action_items'] == before
    assert db.hidden == []


def test_flag_off_render_filter_is_noop(monkeypatch):
    monkeypatch.delenv('TODO_HYGIENE_ENABLED', raising=False)
    db = _StubDB()
    rows = [{'item_id': 'a1', 'task': 'RSVP for a party on June 1'}]
    assert th.filter_expired_past_events(db, UID, rows) == rows
    assert db.hidden == []


# ===========================================================================
# Item 7 — past-event expiry
# ===========================================================================
def test_expiry_linked_event_past(monkeypatch):
    _on(monkeypatch)
    db = _StubDB(pending_rows=[
        {'event_id': 'e1', 'title': "Sophia's 7th Birthday Party",
         'start_time': '2026-06-01', 'child_name': 'Jack'},
    ])
    rows = [{'item_id': 'a1', 'task': "RSVP for Sophia's party",
             'related_event_title': "Sophia's 7th Birthday Party"}]
    out = th.apply_past_event_expiry(db, UID, rows)
    assert out == []
    assert ('u-1', 'a1', 'expired_moment') in db.hidden


def test_expiry_linked_event_future_stays(monkeypatch):
    _on(monkeypatch)
    db = _StubDB(pending_rows=[
        {'event_id': 'e1', 'title': "Sophia's 7th Birthday Party",
         'start_time': '2099-06-01', 'child_name': 'Jack'},
    ])
    rows = [{'item_id': 'a1', 'task': "RSVP for Sophia's party",
             'related_event_title': "Sophia's 7th Birthday Party"}]
    out = th.apply_past_event_expiry(db, UID, rows)
    assert out == rows
    assert db.hidden == []


def test_expiry_absolute_past_date_in_task(monkeypatch):
    _on(monkeypatch)
    db = _StubDB()
    rows = [{'item_id': 'a1', 'task': 'Bring snacks for the picnic on June 1, 2020'}]
    out = th.apply_past_event_expiry(db, UID, rows)
    assert out == []
    assert ('u-1', 'a1', 'expired_moment') in db.hidden


def test_expiry_absolute_future_date_stays(monkeypatch):
    _on(monkeypatch)
    db = _StubDB()
    rows = [{'item_id': 'a1', 'task': 'Bring snacks for the picnic on June 1, 2099'}]
    out = th.apply_past_event_expiry(db, UID, rows)
    assert out == rows
    assert db.hidden == []


def test_expiry_no_date_stays(monkeypatch):
    _on(monkeypatch)
    db = _StubDB()
    rows = [{'item_id': 'a1', 'task': 'Return the take-home folder'}]
    out = th.apply_past_event_expiry(db, UID, rows)
    assert out == rows
    assert db.hidden == []


# ===========================================================================
# Item 8 — admin-residue veto (in todo_promotion, part of the same push)
# ===========================================================================
@pytest.mark.parametrize('task', [
    'Review and accept required policies',
    'Verify parental consent for NBA 2K account access',
    'Give parental consent',
    'Accept the terms',
    'Acknowledge the parent handbook',
    'Review the waiver of liability',
])
def test_admin_residue_veto_fires(task):
    assert admin_residue_veto(task) is True


@pytest.mark.parametrize('task', [
    'Pay $55 registration fee',
    'Accept policies by Friday',
    'Review and accept required policies, balance due',
    'RSVP for the class party',
    'Return the permission slip',
    '',
    None,
])
def test_admin_residue_veto_survives(task):
    assert admin_residue_veto(task) is False


def test_membership_excludes_admin_residue():
    row = {'deadline': '', 'parent_actionable': '1',
           'task': 'Review and accept required policies'}
    assert on_your_list_member(row) is False


def test_membership_admin_residue_with_money_survives():
    row = {'deadline': '', 'parent_actionable': '1',
           'task': 'Review and accept required policies — pay $55 fee'}
    assert on_your_list_member(row) is True


# ===========================================================================
# Item 9 — event-derivable fold
# ===========================================================================
def test_fold_theme_day_pack(monkeypatch):
    _on(monkeypatch)
    db = _StubDB(pending_rows=[
        {'event_id': 'e1', 'title': 'Ramapo Camp Theme Day',
         'start_time': '2099-07-15', 'child_name': 'Lucie'},
    ])
    rows = [{'item_id': 'a1',
             'task': 'Pack themed outfit for Lucie for Ramapo Camp Theme Day'}]
    out = th.apply_event_derivable_fold(db, UID, rows)
    assert out == []
    assert ('u-1', 'a1', 'derivable_from_events') in db.hidden


def test_fold_epipen_does_not_fold(monkeypatch):
    _on(monkeypatch)
    db = _StubDB(pending_rows=[
        {'event_id': 'e1', 'title': 'Ramapo Camp Theme Day',
         'start_time': '2099-07-15', 'child_name': 'Lucie'},
    ])
    rows = [{'item_id': 'a1', 'task': 'Pack Epipen for camp'}]
    out = th.apply_event_derivable_fold(db, UID, rows)
    assert out == rows
    assert db.hidden == []


def test_fold_requires_theme_ish_event(monkeypatch):
    _on(monkeypatch)
    # Event exists and overlaps but is NOT theme-ish (no day/week/spirit/theme/
    # dress) -> a genuine standalone prep task is never folded.
    db = _StubDB(pending_rows=[
        {'event_id': 'e1', 'title': 'Soccer practice at Ramapo field',
         'start_time': '2099-07-15', 'child_name': 'Lucie'},
    ])
    rows = [{'item_id': 'a1', 'task': 'Pack cleats for Ramapo soccer'}]
    out = th.apply_event_derivable_fold(db, UID, rows)
    assert out == rows
    assert db.hidden == []


def test_fold_past_event_is_not_an_anchor(monkeypatch):
    _on(monkeypatch)
    db = _StubDB(pending_rows=[
        {'event_id': 'e1', 'title': 'Ramapo Camp Theme Day',
         'start_time': '2020-07-15', 'child_name': 'Lucie'},
    ])
    rows = [{'item_id': 'a1',
             'task': 'Pack themed outfit for Lucie for Ramapo Camp Theme Day'}]
    out = th.apply_event_derivable_fold(db, UID, rows)
    assert out == rows
    assert db.hidden == []


# ===========================================================================
# Shared membership helper agrees across the three call sites
# ===========================================================================
def _render_filter_members(rows):
    """Mirror of digest_sender's render filter: apply on_your_list_member."""
    from todo_promotion import on_your_list_member as m
    return [r for r in rows if m(r)]


def _durable_reload_members(rows):
    """Mirror of main.py's durable re-load: dated rows always pass, undated go
    through on_your_list_member."""
    from todo_promotion import on_your_list_member as m
    return [r for r in rows
            if (r.get('deadline') or '').strip() or m(r)]


def _done_page_count(rows):
    """Mirror of web_server's done-page open_count."""
    from todo_promotion import on_your_list_member as m
    return len([r for r in rows if m(r)])


def test_shared_membership_agrees_across_sites():
    rows = [
        # kept: undated, pa=1, clean
        {'deadline': '', 'parent_actionable': '1', 'task': 'RSVP for class party'},
        # dropped by membership: pa=0
        {'deadline': '', 'parent_actionable': '0', 'task': 'View Millie photo'},
        # dropped by membership: untagged
        {'deadline': '', 'parent_actionable': None, 'task': 'Something'},
        # dropped by membership: admin residue
        {'deadline': '', 'parent_actionable': '1',
         'task': 'Review and accept required policies'},
        # dated: excluded from the undated surface AND count, but the durable
        # re-load keeps it (it resurfaces in a dated section).
        {'deadline': '2099-07-01', 'parent_actionable': '1', 'task': 'Pay by Jul 1'},
    ]
    undated_members = _render_filter_members(rows)
    # Render filter is applied to already-undated rows in prod; here it also
    # excludes the dated row because on_your_list_member requires no deadline.
    assert len(undated_members) == 1
    assert undated_members[0]['task'] == 'RSVP for class party'

    # The done-page count uses the exact same membership -> same number.
    assert _done_page_count(rows) == 1

    # The durable re-load keeps undated members PLUS every dated row.
    reload_kept = _durable_reload_members(rows)
    assert len(reload_kept) == 2  # the RSVP + the dated 'Pay by Jul 1'
    tasks = {r['task'] for r in reload_kept}
    assert tasks == {'RSVP for class party', 'Pay by Jul 1'}


def test_membership_fail_open_on_garbage():
    assert on_your_list_member(None) is False
    assert on_your_list_member('not a dict') is False
    assert on_your_list_member({}) is False


# FYI-lead veto (founder, 2026-07-13: 'Note that Camp Central and Central
# Synagogue Nursery School cannot apply any lotions...' rendered as a to-do).
def test_note_that_lead_is_vetoed():
    from todo_promotion import admin_residue_veto
    assert admin_residue_veto(
        'Note that Camp Central and Central Synagogue Nursery School cannot '
        'apply any lotions or sunscreen') is True
    assert admin_residue_veto('Please note that pickup moves to 2pm') is True
    assert admin_residue_veto('FYI camp photos are posted weekly') is True


def test_note_that_with_money_or_deadline_survives():
    from todo_promotion import admin_residue_veto
    assert admin_residue_veto(
        'Note that the $80 balance is due Friday') is False


def test_normal_tasks_unaffected_by_fyi_lead():
    from todo_promotion import admin_residue_veto
    assert admin_residue_veto('Send a note to the teacher about pickup') is False
    assert admin_residue_veto('RSVP to the party') is False
