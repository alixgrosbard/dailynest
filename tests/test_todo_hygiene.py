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


# ===========================================================================
# Item 2 (2026-07-14) — navigational-instruction veto (in todo_promotion)
# ===========================================================================
@pytest.mark.parametrize('task', [
    'Check Ramapo Camp Portal for new message from camp office',
    'Check the parent portal for new messages',
    'Log in to your account for the latest announcement',
    'Log in to the app for a new update',
    'Visit the website for camp news',
    'Please check the inbox for new messages',
])
def test_nav_instruction_veto_fires(task):
    from todo_promotion import admin_residue_veto
    assert admin_residue_veto(task) is True


@pytest.mark.parametrize('task', [
    # concrete deliverables override the veto — real tasks
    'Check SchoolDoc account to update health forms',
    'Log in to portal to sign the waiver',
    'Log in to the parent portal to pay the $55 deposit',
    'Visit the website to register for the fall session',
    'Check the portal and submit the medical form',
    # not a nav instruction at all
    'RSVP to the class party',
    'Return the permission slip',
    'Check the weather before the field trip',
])
def test_nav_instruction_veto_survives(task):
    from todo_promotion import admin_residue_veto
    assert admin_residue_veto(task) is False


def test_membership_excludes_nav_instruction():
    row = {'deadline': '', 'parent_actionable': '1',
           'task': 'Check Ramapo Camp Portal for new message from camp office'}
    assert on_your_list_member(row) is False


def test_membership_keeps_nav_instruction_with_deliverable():
    row = {'deadline': '', 'parent_actionable': '1',
           'task': 'Check SchoolDoc account to update health forms'}
    assert on_your_list_member(row) is True


# ===========================================================================
# Item 1 (2026-07-14) — undated near-duplicate collapse
# ===========================================================================
def test_dup_collapse_folds_founder_pair(monkeypatch):
    _on(monkeypatch)
    rows = [
        {'item_id': 'a1', 'child_name': 'Jack',
         'task': 'Complete required pre-camp forms for Future Stars'},
        {'item_id': 'a2', 'child_name': 'Jack',
         'task': 'Submit required camper forms for Future Stars Southampton',
         'deadline': ''},
    ]
    out = th.collapse_undated_dups(rows)
    assert len(out) == 1
    # The richer (longer, more distinctive tokens) row wins.
    assert out[0]['item_id'] == 'a2'


def test_dup_collapse_flag_off_is_noop(monkeypatch):
    monkeypatch.delenv('TODO_HYGIENE_ENABLED', raising=False)
    rows = [
        {'item_id': 'a1', 'child_name': 'Jack',
         'task': 'Complete required pre-camp forms for Future Stars'},
        {'item_id': 'a2', 'child_name': 'Jack',
         'task': 'Submit required camper forms for Future Stars Southampton'},
    ]
    assert th.collapse_undated_dups(rows) == rows


def test_dup_collapse_generic_overlap_does_not_fold(monkeypatch):
    _on(monkeypatch)
    # Both share only GENERIC tokens (submit/required/form) — no distinctive
    # program name in common -> NOT the same task, both stay.
    rows = [
        {'item_id': 'a1', 'child_name': 'Jack',
         'task': 'Submit the required medical form'},
        {'item_id': 'a2', 'child_name': 'Jack',
         'task': 'Submit the required transportation form'},
    ]
    out = th.collapse_undated_dups(rows)
    assert len(out) == 2


def test_dup_collapse_different_kids_do_not_fold(monkeypatch):
    _on(monkeypatch)
    rows = [
        {'item_id': 'a1', 'child_name': 'Jack',
         'task': 'Submit forms for Future Stars Southampton'},
        {'item_id': 'a2', 'child_name': 'Lucie',
         'task': 'Submit forms for Future Stars Southampton'},
    ]
    out = th.collapse_undated_dups(rows)
    assert len(out) == 2


def test_dup_collapse_unattributed_twins_fold(monkeypatch):
    _on(monkeypatch)
    rows = [
        {'item_id': 'a1', 'child_name': 'Family',
         'task': 'Check Ramapo Camp portal for a new message'},
        {'item_id': 'a2', 'child_name': '',
         'task': 'Check the Ramapo Camp portal for new messages'},
    ]
    out = th.collapse_undated_dups(rows)
    assert len(out) == 1


def test_dup_collapse_three_way_cluster(monkeypatch):
    _on(monkeypatch)
    # The blairfrosenberg 'Check Ramapo Camp portal' x N case collapses to one.
    rows = [
        {'item_id': 'a1', 'child_name': 'Ari',
         'task': 'Check Ramapo Camp portal for new message'},
        {'item_id': 'a2', 'child_name': 'Ari',
         'task': 'Check the Ramapo Camp portal for a new message from camp'},
        {'item_id': 'a3', 'child_name': 'Ari',
         'task': 'Please check Ramapo Camp portal for new messages'},
    ]
    out = th.collapse_undated_dups(rows)
    assert len(out) == 1


def test_dup_collapse_does_not_touch_unrelated(monkeypatch):
    _on(monkeypatch)
    rows = [
        {'item_id': 'a1', 'child_name': 'Jack',
         'task': 'Submit forms for Future Stars Southampton'},
        {'item_id': 'a2', 'child_name': 'Jack',
         'task': 'Buy cleats for the soccer tournament'},
    ]
    out = th.collapse_undated_dups(rows)
    assert len(out) == 2


def test_dup_collapse_richer_wins_by_context(monkeypatch):
    _on(monkeypatch)
    rows = [
        {'item_id': 'a1', 'child_name': 'Jack',
         'task': 'Future Stars Southampton forms'},
        {'item_id': 'a2', 'child_name': 'Jack',
         'task': 'Future Stars Southampton forms',
         'context': 'Due before the first day of camp on July 7'},
    ]
    out = th.collapse_undated_dups(rows)
    assert len(out) == 1
    assert out[0]['item_id'] == 'a2'
