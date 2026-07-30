"""Phase-in specimen END TO END through the canonical parse path
(claude_parser.parse_emails with the model seam injected — same offline
harness as test_closure_schedule_change_routing).

The injected model output mirrors one-for-one the 14 items production
extracted from the founder's real Pre-K transition email on 2026-07-16.
Pinned here:

  * FLAGS OFF = byte-identical to today — which on this specimen means the
    pre-existing date-blind same-email dedup collapses 13 events to 6,
    keeping the Group-B-only row while deleting the family's timed rows.
    (That silent-delete is a PRE-EXISTING defect this pin documents; the two
    flags below are its fix for the phase-in class.)
  * PHASE_IN_GROUP_SCOPE + PHASE_IN_DAY_COLLAPSE ON = one row per day for
    the family, the Group-B-only row reframed and folded ("No lunch for
    Group A" in the Sep 15 description), notes preserved, the 11 good items
    (10 events + 1 action) intact, and the audit's grid scorer confirms:
    every family day covered, zero other-group rows, zero duplicate days.
  * Each flag works alone (independent rollback).

Dates are September 2026 — move them forward when the real clock passes them
(the parser's past-date filter uses the real clock).
"""
import json
import os
import sys
import types

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import september_class_audit as sca
from claude_parser import ClaudeParser
from tests.phasein_fixture import (FAMILY_GRID_DATES, MODEL_RESPONSE,
                                   SPECIMEN_DEMANDS, SPECIMEN_EMAIL)

SCOPE = 'PHASE_IN_GROUP_SCOPE'
COLLAPSE = 'PHASE_IN_DAY_COLLAPSE'


class _FakeResp:
    stop_reason = 'end_turn'

    def __init__(self, payload=None):
        text = json.dumps(payload if payload is not None else {
            'events': [], 'action_items': [],
            'schedule_changes': [], 'items_to_bring': []})
        self.content = [types.SimpleNamespace(text=text)]


def _parse():
    class _FakeMessages:
        def create(self, **kwargs):
            prompt = kwargs['messages'][0]['content']
            if 'EMAILS TO ANALYZE' not in prompt:
                return _FakeResp()      # completeness/summary/verifier passes
            return _FakeResp(MODEL_RESPONSE)

    parser = ClaudeParser(
        user_name='Alix',
        known_children=[{'name': 'Lucie'}],
        user_email='alixgrosbard@gmail.com',
        timezone='America/New_York',
    )
    parser.client = types.SimpleNamespace(messages=_FakeMessages())
    return parser.parse_emails([dict(SPECIMEN_EMAIL)])


def _set(monkeypatch, scope, collapse):
    for flag, val in ((SCOPE, scope), (COLLAPSE, collapse)):
        if val:
            monkeypatch.setenv(flag, '1')
        else:
            monkeypatch.delenv(flag, raising=False)


def _dates(events):
    return sorted((e.get('date') or '')[:10] for e in events)


def _titles(events):
    return [e.get('title') or '' for e in events]


# ---------------------------------------------------------------------------
# flags OFF — byte-identical to today (pinned, defect and all)
# ---------------------------------------------------------------------------

def test_flags_off_is_todays_behavior(monkeypatch):
    _set(monkeypatch, False, False)
    out = _parse()
    assert _dates(out['events']) == [
        '2026-09-09', '2026-09-11', '2026-09-15', '2026-09-18',
        '2026-09-21', '2026-09-22']
    # The defect this pins: the other-group row SURVIVES today while the
    # family's timed Sep 10/15/16 rows were silently merged away.
    assert any('Group B only' in t for t in _titles(out['events']))
    assert len(out['action_items']) == 1


# ---------------------------------------------------------------------------
# both flags ON — the fixed shape
# ---------------------------------------------------------------------------

def test_flags_on_one_row_per_day(monkeypatch):
    _set(monkeypatch, True, True)
    out = _parse()
    assert _dates(out['events']) == [
        '2026-09-09', '2026-09-10', '2026-09-11', '2026-09-14', '2026-09-15',
        '2026-09-16', '2026-09-17', '2026-09-18', '2026-09-21', '2026-09-22']


def test_flags_on_no_other_group_row_and_no_guessy_reframe(monkeypatch):
    _set(monkeypatch, True, True)
    out = _parse()
    text = ' | '.join(_titles(out['events']))
    assert 'Group B only' not in text
    # The reframe is the airtight complement, folded into the family's
    # timed Sep 15 row — stated, not guessed.
    sep15 = [e for e in out['events']
             if (e.get('date') or '').startswith('2026-09-15')]
    assert len(sep15) == 1
    assert 'Group A (8:45–12:00pm)' in sep15[0]['title']
    assert 'No lunch for Group A' in (sep15[0].get('description') or '')


def test_flags_on_specific_rows_keep_their_times_and_notes(monkeypatch):
    _set(monkeypatch, True, True)
    out = _parse()
    by_day = {(e.get('date') or '')[:10]: e for e in out['events']}
    assert by_day['2026-09-10']['title'] == \
        'Pre-K Transition — Group A (8:45–10:00am)'
    assert 'shortened day, no lunch' in \
        (by_day['2026-09-10'].get('description') or '')
    assert by_day['2026-09-11']['title'] == \
        'Pre-K Transition — Group A (10:30–11:45am)'
    assert 'shortened day, no lunch' in \
        (by_day['2026-09-11'].get('description') or '')


def test_flags_on_the_good_rows_survive_untouched(monkeypatch):
    """The founder's do-not-regress list: whole-group rows, the everyone
    lunch row, the closure, orientation, and the regular-schedule start all
    survive verbatim, plus the action item — 11 good items in, 11 out."""
    _set(monkeypatch, True, True)
    out = _parse()
    titles = _titles(out['events'])
    for keeper in ('Pre-K Orientation for Parents',
                   'Pre-K Transition — Whole Group (8:45–11:00am)',
                   'Pre-K Transition — Group A (8:45–12:00pm)',
                   'Pre-K Transition — Group A (8:45am–1:00pm, lunch day)',
                   'Pre-K Transition — Whole Group (8:45am–1:00pm, lunch for all)',
                   'Pre-K Transition – Lunch for everyone',
                   'School closed — Yom Kippur',
                   'Pre-K Regular Schedule Begins (8:45am–2:50pm)'):
        assert keeper in titles, f'{keeper!r} must survive verbatim'
    assert len(out['events']) == 10
    assert len(out['action_items']) == 1
    assert 'Bella Price' in out['action_items'][0]['task']


def test_flags_on_nothing_lands_hidden_from_this_specimen(monkeypatch):
    # On THIS specimen the other-group row takes the reframe path, so the
    # hidden footer stays empty — nothing about this family was dropped.
    _set(monkeypatch, True, True)
    out = _parse()
    assert not [h for h in (out.get('_hidden_events') or [])
                if h.get('hidden_reason') == 'other_group']


def test_flags_on_audit_grid_scorer_confirms_the_fix(monkeypatch):
    """Close the loop: grade the flag-ON pipeline output with the extended
    phase_in demand scorer. Every family day covered, zero other-group rows,
    zero duplicate days. (Times stay honestly imperfect: production's Sep 18
    row genuinely carries no 8:45 start, and the fix does not invent one.)"""
    _set(monkeypatch, True, True)
    out = _parse()
    extracted = {'events': out['events'], 'action_items': out['action_items'],
                 'schedule_changes': out.get('schedule_changes') or [],
                 'items_to_bring': out.get('items_to_bring') or [],
                 'kid_profile_signals': []}
    r = sca.score_email_class('phase_in', SPECIMEN_DEMANDS, extracted, True)
    d = r['detail']
    assert d['dates_missing'] == []
    assert d['dates_covered'] == FAMILY_GRID_DATES
    assert d['other_group_rows'] == []
    assert d['duplicate_days'] == []
    assert d['time_misses'] == ['2026-09-18 8:45am']
    assert r['verdict'] == 'EXTRACTED_PARTIAL'   # honest: that time IS missing


# ---------------------------------------------------------------------------
# each flag alone — independent rollback
# ---------------------------------------------------------------------------

def test_scope_alone_still_removes_the_other_group_row(monkeypatch):
    _set(monkeypatch, True, False)
    out = _parse()
    assert 'Group B only' not in ' | '.join(_titles(out['events']))


def test_collapse_alone_leaves_group_scoping_off(monkeypatch):
    _set(monkeypatch, False, True)
    out = _parse()
    titles = ' | '.join(_titles(out['events']))
    # Day collapse fixed the duplicates but does NOT touch other-group rows
    # (disjoint groups never merge) — proving the flags are independent.
    assert 'Group B only' in titles
    dates = _dates(out['events'])
    assert dates.count('2026-09-10') == 1
    assert dates.count('2026-09-11') == 1
    assert dates.count('2026-09-15') == 2   # Group A row + the B-only row
