"""TODO_SURFACE — show DATED to-dos as proper "To do" rows, stop faking them
into event rows. Founder intent (2026-06-07, clarified): DATED to-dos show as
to-dos; UNDATED to-dos are hidden (noise); don't promote to-dos into events.

PART 1: a dated OPEN to-do renders via the existing v2 action-row path
("Due <date>" framing), NOT as a duplicate event row. Undated -> not shown.
PART 2: when the gate is ON, promote_dated_todos_to_events stops minting
standalone events for dated to-dos — EXCEPT camp-prep to-dos tied to a camp
event, which stay promoted so the render-time camp fold keeps them under the
camp card. Gate OFF -> promotion is byte-identical to the pre-flag behavior.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import pytest

from todo_promotion import (
    promote_dated_todos_to_events,
    todo_surface_enabled,
    TODO_SURFACE_FOUNDER_ALLOWLIST,
)
from digest_sender import DigestSender

FOUNDER = 'alixgrosbard@gmail.com'
NON_FOUNDER = 'someone.else@example.com'
RAMAPO = 'Ramapo Country Day Camp <office@ramapocamp.com>'


def _data(actions, events=None):
    return {'events': list(events or []), 'action_items': list(actions)}


def _sender():
    return DigestSender(None, 'https://dailynest.io', None, user_id=None)


# ===========================================================================
# Gate helper
# ===========================================================================

def test_gate_founder_on_by_default(monkeypatch):
    monkeypatch.delenv('TODO_SURFACE', raising=False)
    assert todo_surface_enabled(FOUNDER) is True
    assert todo_surface_enabled(' ALIXGROSBARD@GMAIL.COM ') is True
    assert FOUNDER in TODO_SURFACE_FOUNDER_ALLOWLIST


def test_gate_fleet_wide_on_by_default(monkeypatch):
    # Ramped 2026-07-19 (founder go): unset env = ON for everyone.
    monkeypatch.delenv('TODO_SURFACE', raising=False)
    assert todo_surface_enabled(NON_FOUNDER) is True
    assert todo_surface_enabled(None) is True


def test_gate_env_ramps_fleet(monkeypatch):
    for val in ('1', 'true', 'yes', 'on', 'ON'):
        monkeypatch.setenv('TODO_SURFACE', val)
        assert todo_surface_enabled(NON_FOUNDER) is True


def test_gate_env_off_value_is_one_switch_rollback(monkeypatch):
    # The kill switch wins over the allowlist (founder included).
    for val in ('0', 'false', 'no', 'off', 'OFF'):
        monkeypatch.setenv('TODO_SURFACE', val)
        assert todo_surface_enabled(FOUNDER) is False
        assert todo_surface_enabled(NON_FOUNDER) is False


def test_gate_fail_open_to_false(monkeypatch):
    import todo_promotion as tp

    class _Boom:
        def get(self, *a, **k):
            raise RuntimeError('env blew up')
    saved = tp.os.environ
    try:
        tp.os.environ = _Boom()
        # Fail-open -> False == today's promotion behavior (item still shows).
        assert todo_surface_enabled(FOUNDER) is False
    finally:
        tp.os.environ = saved


# ===========================================================================
# PART 2 — gated promotion
# ===========================================================================

def test_gate_off_dated_todo_still_becomes_event_byte_identical(monkeypatch):
    # Kill switch (=0) -> exact pre-surface behavior: dated to-do
    # is promoted to an event. This is the rollback path.
    monkeypatch.setenv('TODO_SURFACE', '0')
    d = _data([{'task': 'Return the Take-Home Folder', 'deadline': '2026-06-08',
                'urgency': 'medium', 'child': 'Jack', 'gmail_id': 'm1'}])
    n = promote_dated_todos_to_events(d, user_email=NON_FOUNDER)
    assert n == 1
    assert d['events'][0]['title'] == 'Return the Take-Home Folder'
    assert d['events'][0]['_promoted_from_todo'] is True


def test_gate_off_default_no_email_byte_identical(monkeypatch):
    # Kill switch (=0), no user_email -> promotes (legacy contract preserved
    # under rollback).
    monkeypatch.setenv('TODO_SURFACE', '0')
    d = _data([{'task': 'Send the permission slip', 'deadline': '2026-06-09'}])
    assert promote_dated_todos_to_events(d) == 1


def test_gate_on_non_camp_dated_todo_not_promoted():
    # Founder, gate ON -> a NON-camp dated to-do is NOT minted as an event
    # (it renders via the To-do surface instead). The original to-do is kept.
    d = _data([{'task': 'Return the Take-Home Folder', 'deadline': '2026-06-08',
                'urgency': 'medium', 'child': 'Jack', 'gmail_id': 'm1'}])
    n = promote_dated_todos_to_events(d, user_email=FOUNDER)
    assert n == 0
    assert d['events'] == []                       # NO duplicate event row
    assert len(d['action_items']) == 1             # still a to-do


def test_gate_on_env_ramps_non_founder(monkeypatch):
    monkeypatch.setenv('TODO_SURFACE', '1')
    d = _data([{'task': 'Pay book-fair money', 'deadline': '2026-06-08',
                'urgency': 'medium'}])
    assert promote_dated_todos_to_events(d, user_email=NON_FOUNDER) == 0
    assert d['events'] == []


def test_gate_on_camp_prep_todo_shared_source_is_promoted():
    # Founder, gate ON. A camp-prep dated to-do that SHARES the source email of a
    # camp-sender EVENT stays promoted, so the render-time camp fold keeps it
    # under the camp card (not floating in the To-do section).
    camp_event = {'title': 'Ramapo Country Day Camp', 'date': '2026-06-29',
                  'gmail_id': 'camp1', 'source_sender': RAMAPO, 'child': 'Lucie'}
    todo = {'task': 'Label all camp belongings with first and last names',
            'deadline': '2026-06-29', 'urgency': 'medium', 'gmail_id': 'camp1',
            'child': 'Lucie'}
    d = _data([todo], events=[camp_event])
    n = promote_dated_todos_to_events(d, user_email=FOUNDER)
    assert n == 1
    minted = [e for e in d['events'] if e.get('_promoted_from_todo')]
    assert len(minted) == 1
    assert minted[0]['title'].startswith('Label all camp belongings')


def test_gate_on_camp_prep_todo_same_date_camp_sender_is_promoted():
    # Camp-tie via the second arm: the to-do's OWN sender is a camp sender on a
    # date the camp also has an event on (different source email).
    camp_event = {'title': 'Ramapo Country Day Camp', 'date': '2026-06-29',
                  'gmail_id': 'campA', 'source_sender': RAMAPO}
    todo = {'task': 'Store the camp office number in your phone',
            'deadline': '2026-06-29', 'urgency': 'medium', 'gmail_id': 'campB',
            'source_sender': RAMAPO}
    d = _data([todo], events=[camp_event])
    assert promote_dated_todos_to_events(d, user_email=FOUNDER) == 1


def test_gate_on_non_camp_todo_alongside_camp_split():
    # The split: in one digest, the camp-prep to-do folds (promoted) while a
    # sibling non-camp dated to-do goes to the To-do surface (not promoted).
    camp_event = {'title': 'Ramapo Country Day Camp', 'date': '2026-06-29',
                  'gmail_id': 'camp1', 'source_sender': RAMAPO}
    camp_todo = {'task': 'Send a labeled change of clothes', 'deadline': '2026-06-29',
                 'urgency': 'medium', 'gmail_id': 'camp1'}
    school_todo = {'task': 'Sign the field-trip permission slip', 'deadline': '2026-06-10',
                   'urgency': 'medium', 'gmail_id': 'school1',
                   'source_sender': 'office@fultonschool.org'}
    d = _data([camp_todo, school_todo], events=[camp_event])
    n = promote_dated_todos_to_events(d, user_email=FOUNDER)
    assert n == 1
    minted = [e for e in d['events'] if e.get('_promoted_from_todo')]
    assert [e['title'] for e in minted] == ['Send a labeled change of clothes']
    # The school to-do is NOT an event — it surfaces via the To-do section.
    assert not any('field-trip' in (e.get('title') or '') for e in d['events'])


def test_gate_on_undated_todo_never_shown():
    # Undated = noise -> never promoted, regardless of gate (founder intent).
    d = _data([{'task': 'Find a safe place for the math packet', 'deadline': None,
                'urgency': 'medium'}])
    assert promote_dated_todos_to_events(d, user_email=FOUNDER) == 0
    assert d['events'] == []


# ===========================================================================
# PART 1 — the To-do surface renders dated to-dos (the existing action path)
# ===========================================================================

def test_dated_todo_renders_as_to_do_row_with_due():
    # A dated to-do renders via the existing v2 action-row path with a date
    # label (not "Ongoing"), NOT as an event row.
    html = _sender()._v2_render_sorted_rows(
        [{'task': 'Return the Take-Home Folder', 'child': 'Jack',
          'deadline': '2026-06-08'}],
        [],
    )
    assert 'Return the Take-Home Folder' in html
    assert 'Ongoing' not in html                    # it's dated, not undated


def test_near_term_unpromoted_dated_todo_still_renders():
    # SAFETY: the completeness/near-term floor protects EVENTS only. With
    # promotion suppressed (gate ON), a near-term dated to-do that is NOT an
    # event must still render in the To-do surface (no vanish).
    d = _data([{'task': 'Submit the medical form', 'deadline': '2026-06-30',
                'urgency': 'high', 'child': 'Lucie', 'gmail_id': 'm9'}])
    assert promote_dated_todos_to_events(d, user_email=FOUNDER) == 0
    assert d['events'] == []                         # not promoted
    html = _sender()._v2_render_sorted_rows(d['action_items'], [])
    assert 'Submit the medical form' in html         # still shows as a To do


# ===========================================================================
# Camp fold (render layer) — a camp-prep dated to-do folds under the camp card
# ===========================================================================

def _camp_firstday_event(src, title, sender=RAMAPO, date='2026-06-29'):
    return {'title': title, 'description': '', 'date': date, 'gmail_id': src,
            'source_email_id': src, 'event_id': f'ev-{src}',
            'source_sender': sender, 'child': 'Lucie'}


def test_camp_prep_todo_folds_under_camp_card_not_floating():
    # The render-time camp fold (default-ON) folds a camp-prep to-do that shares
    # a camp event's source email UNDER the first-day camp card; it does not
    # float as a standalone row. (A first-day-anchored cluster is the realistic
    # shape; my promotion change keeps the to-do promoted so it stays in this
    # set rather than going to the To-do surface.)
    events = [
        _camp_firstday_event('camp1', 'Ramapo Country Day Camp: First Day'),
        _camp_firstday_event('camp1', 'Send a labeled change of clothes'),
        _camp_firstday_event('camp1', 'Be at 79th St. & Columbus at 8:00 AM'),
    ]
    todo = {'task': 'Label all camp belongings with first and last names',
            'deadline': '2026-06-29', 'child': 'Lucie', 'gmail_id': 'camp1',
            'source_email_id': 'camp1', '_action_id': 'ac-1'}
    s = DigestSender.__new__(DigestSender)
    s._cached_user_email = FOUNDER
    actions_out, events_out = s._v2_fold_camp_firstday_cross_bin(
        [todo], events, FOUNDER)
    # The to-do is folded in (not a standalone action row).
    assert not any('Label all camp belongings' in (a.get('task') or '')
                   for a in actions_out)
    sub_texts = ' || '.join(
        (sl.get('text') or '')
        for e in events_out for sl in (e.get('_sublines') or []))
    assert 'Label all camp belongings' in sub_texts
