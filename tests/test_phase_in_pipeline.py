"""Phase-in specimen END TO END through the canonical parse path
(claude_parser.parse_emails with the model seam injected — same offline
harness as test_closure_schedule_change_routing).

The injected model output mirrors one-for-one the 14 items production
extracted from the founder's real Pre-K transition email on 2026-07-16.
Pinned here:

  * FLAGS OFF = byte-identical to today — which on this specimen means the
    pre-existing date-blind same-email dedup collapses 13 events to 6,
    keeping the Group-B-only row while deleting the family's timed rows.
  * PHASE_IN_GROUP_SCOPE ON: the Group-B-only row is HIDDEN recoverably
    (hidden_reason + _filter_reason = 'other_group') before dedup — never a
    rewrite, never a silent delete.
  * PHASE_IN_DAY_COLLAPSE ON: a series' same-day generic/specific twins fold
    (the timed row survives, the generic note lands in its description).
  * The pre-existing CROSS-DAY over-merge still deletes real grid days with
    both flags ON — that class is deferred to DEDUP_CROSS_DATE_GUARD (built
    separately); the audit close-the-loop test pins the missing days
    honestly so the class can't be declared done early.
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
from tests.phasein_fixture import MODEL_RESPONSE, SPECIMEN_DEMANDS, SPECIMEN_EMAIL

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
    parser.as_of_date = min(
        event['date'][:10] for event in MODEL_RESPONSE['events'])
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
# both flags ON — the fixed shape (within this change's scope)
# ---------------------------------------------------------------------------

def test_flags_on_other_group_row_hidden_recoverably(monkeypatch):
    _set(monkeypatch, True, True)
    out = _parse()
    assert 'Group B only' not in ' | '.join(_titles(out['events']))
    hidden = [h for h in (out.get('_hidden_events') or [])
              if h.get('hidden_reason') == 'other_group']
    assert len(hidden) == 1
    assert 'Lunch for Group B only' in hidden[0]['title']
    # The key the persistence loop writes to the DB — without it the row
    # would land as reason 'unknown' and be unfindable by a recurrence check.
    assert hidden[0]['_filter_reason'] == 'other_group'
    # Hidden verbatim: no generated complement sentence anywhere.
    assert 'No lunch for Group A' not in json.dumps(out.get('events') or [])


def test_flags_on_same_day_twin_folds_note_into_timed_row(monkeypatch):
    _set(monkeypatch, True, True)
    out = _parse()
    sep11 = [e for e in out['events']
             if (e.get('date') or '').startswith('2026-09-11')]
    assert len(sep11) == 1
    assert '10:30' in sep11[0]['title']
    assert 'shortened day, no lunch' in (sep11[0].get('description') or '')


def test_flags_on_surviving_good_rows_untouched(monkeypatch):
    _set(monkeypatch, True, True)
    out = _parse()
    titles = _titles(out['events'])
    for keeper in ('Pre-K Orientation for Parents',
                   'Pre-K Transition – Lunch for everyone',
                   'School closed — Yom Kippur',
                   'Pre-K Regular Schedule Begins (8:45am–2:50pm)'):
        assert keeper in titles, f'{keeper!r} must survive verbatim'
    assert len(out['action_items']) == 1
    assert 'Bella Price' in out['action_items'][0]['task']


def test_flags_on_audit_grades_the_output_honestly(monkeypatch):
    """Close the loop with the extended phase_in demand scorer. What these
    two flags fixed: ZERO other-group rows, ZERO duplicate days. What they
    did NOT fix (and must stay visible): the pre-existing cross-day
    over-merge still deletes real grid days — dates_missing names them, so
    the scorecard cannot call this class done until DEDUP_CROSS_DATE_GUARD
    lands. Update this pin when it does."""
    _set(monkeypatch, True, True)
    out = _parse()
    extracted = {'events': out['events'], 'action_items': out['action_items'],
                 'schedule_changes': out.get('schedule_changes') or [],
                 'items_to_bring': out.get('items_to_bring') or [],
                 'kid_profile_signals': []}
    r = sca.score_email_class('phase_in', SPECIMEN_DEMANDS, extracted, True)
    d = r['detail']
    assert r['verdict'] == 'EXTRACTED_PARTIAL'
    assert d['other_group_rows'] == []          # defect 1 fixed
    assert d['duplicate_days'] == []            # defect 2 (same-day) fixed
    # The still-open cross-day class, named day by day:
    assert d['dates_missing'] == ['2026-09-10', '2026-09-14', '2026-09-15',
                                  '2026-09-16', '2026-09-17']
    assert d['dates_covered'] == ['2026-09-09', '2026-09-11', '2026-09-18',
                                  '2026-09-22']


# ---------------------------------------------------------------------------
# each flag alone — independent rollback
# ---------------------------------------------------------------------------

def test_scope_alone_still_removes_the_other_group_row(monkeypatch):
    _set(monkeypatch, True, False)
    out = _parse()
    assert 'Group B only' not in ' | '.join(_titles(out['events']))
    hidden = [h for h in (out.get('_hidden_events') or [])
              if h.get('hidden_reason') == 'other_group']
    assert len(hidden) == 1


def test_collapse_alone_leaves_group_scoping_off(monkeypatch):
    _set(monkeypatch, False, True)
    out = _parse()
    # Day collapse folds the same-day twin it reaches but does NOT touch
    # other-group rows — proving the flags are independent.
    assert 'Group B only' in ' | '.join(_titles(out['events']))
    assert not out.get('_hidden_events')
    sep11 = [e for e in out['events']
             if (e.get('date') or '').startswith('2026-09-11')]
    assert len(sep11) == 1
    assert 'shortened day, no lunch' in (sep11[0].get('description') or '')
