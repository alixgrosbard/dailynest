"""Phase-in GROUP SCOPING unit tests (group_scope.py, flag
PHASE_IN_GROUP_SCOPE — September fall-readiness, phase-in defect 1).

The specimen: body says "Your child is in *GROUP A.*", yet production
emitted "Pre-K Transition – Lunch for Group B only" for this family.

Drop-vs-reframe contract pinned here:
  * EVENTS matching the airtight "<noun> for Group X only" complement are
    REFRAMED ("No lunch for Group A") — the "only" makes it strict logic.
  * Every other exclusively-other-group EVENT is HIDDEN recoverably
    (hidden_reason='other_group'), never silently deleted.
  * ACTIONS are never reframed — other-group instructions take the hide path.
  * Whole-group / multi-group / no-group / our-group rows are NEVER touched.
  * No family-group statement, or an ambiguous one -> the pass is a no-op.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import group_scope as gs
from tests.phasein_fixture import SPECIMEN_EMAIL


# ---------------------------------------------------------------------------
# detect_family_group
# ---------------------------------------------------------------------------

def test_detects_group_from_the_specimen_body():
    assert gs.detect_family_group(SPECIMEN_EMAIL['body']) == 'A'


def test_markdown_emphasis_does_not_hide_the_assignment():
    assert gs.detect_family_group('Your child is in *GROUP B.*') == 'B'
    assert gs.detect_family_group('Your child is in _Group 2_.') == '2'


def test_no_assignment_returns_none():
    assert gs.detect_family_group('See the attached schedule for '
                                  'Group A and Group B times.') is None
    assert gs.detect_family_group('') is None
    assert gs.detect_family_group(None) is None


def test_conflicting_assignments_abstain():
    body = ('Your child is in GROUP A.\n\n'
            '> Forwarded: Your child is in GROUP B.')
    assert gs.detect_family_group(body) is None


def test_other_peoples_group_sentences_do_not_count():
    # "Group B students will..." carries no YOUR-child anchor.
    assert gs.detect_family_group('Group B students will eat lunch at '
                                  'noon.') is None


# ---------------------------------------------------------------------------
# mentioned_groups
# ---------------------------------------------------------------------------

def test_mentioned_groups_single_and_multi():
    assert gs.mentioned_groups('Pre-K Transition — Group A (8:45–10:00am)') \
        == ({'A'}, False)
    assert gs.mentioned_groups(
        'Pre-K Transition – Group A & B (shortened day)') == ({'A', 'B'}, False)
    assert gs.mentioned_groups('Groups A and B — no lunch') == ({'A', 'B'}, False)


def test_mentioned_groups_all_markers():
    for text in ('Whole Group (8:45–11:00am)', 'Lunch for everyone',
                 'lunch for all', 'All groups meet at 9'):
        groups, has_all = gs.mentioned_groups(text)
        assert has_all, text
    assert gs.mentioned_groups('Picture Day') == (set(), False)


def test_mentioned_groups_ignores_prose_letters():
    # "a" as an article never reads as Group A.
    assert gs.mentioned_groups('Bring a snack and a water bottle') == (set(), False)


# ---------------------------------------------------------------------------
# _reframe_title — the one airtight complement
# ---------------------------------------------------------------------------

def test_reframe_lunch_for_other_group_only():
    out = gs._reframe_title('Pre-K Transition – Lunch for Group B only', 'A')
    assert out == 'Pre-K Transition – No lunch for Group A'


def test_reframe_keeps_leading_separator():
    out = gs._reframe_title('Lunch for Group B only', 'A')
    assert out == 'No lunch for Group A'


def test_no_reframe_when_it_names_our_own_group():
    assert gs._reframe_title('Lunch for Group A only', 'A') is None


def test_no_reframe_without_the_only_qualifier():
    # "Lunch for Group B" (no "only") does NOT imply we get none — that
    # complement would be a guess, so no reframe (the hide path owns it).
    assert gs._reframe_title('Lunch for Group B', 'A') is None


def test_no_reframe_for_long_clauses():
    assert gs._reframe_title(
        'Please pack a full change of extra clothes for Group B only',
        'A') is None


# ---------------------------------------------------------------------------
# apply_group_scope
# ---------------------------------------------------------------------------

def _results(events=None, actions=None):
    return {'events': list(events or []), 'action_items': list(actions or []),
            'schedule_changes': [], 'items_to_bring': []}


def _ev(title, date='2026-09-15', gid=SPECIMEN_EMAIL['id']):
    return {'title': title, 'date': date, 'child': 'Lucie', 'gmail_id': gid}


def test_other_group_timed_row_is_hidden_recoverably():
    res = _results(events=[
        _ev('Pre-K Transition — Group B (10:30–11:45am)'),
        _ev('Pre-K Transition — Group A (8:45–12:00pm)'),
    ])
    counts = gs.apply_group_scope(res, [SPECIMEN_EMAIL])
    assert counts == {'hidden': 1, 'reframed': 0}
    assert [e['title'] for e in res['events']] == \
        ['Pre-K Transition — Group A (8:45–12:00pm)']
    hidden = res['_hidden_events']
    assert len(hidden) == 1
    assert hidden[0]['hidden_reason'] == 'other_group'
    assert 'Group B' in hidden[0]['title']


def test_lunch_only_row_is_reframed_not_hidden():
    res = _results(events=[_ev('Pre-K Transition – Lunch for Group B only')])
    counts = gs.apply_group_scope(res, [SPECIMEN_EMAIL])
    assert counts == {'hidden': 0, 'reframed': 1}
    assert res['events'][0]['title'] == \
        'Pre-K Transition – No lunch for Group A'
    assert res['events'][0]['_group_scope'] == 'reframed'
    assert '_hidden_events' not in res


def test_actions_never_reframe_always_hide():
    res = _results(actions=[
        {'task': 'Pack lunch for Group B only', 'child': 'Lucie',
         'gmail_id': SPECIMEN_EMAIL['id']}])
    counts = gs.apply_group_scope(res, [SPECIMEN_EMAIL])
    assert counts == {'hidden': 1, 'reframed': 0}
    assert res['action_items'] == []
    assert res['_hidden_actions'][0]['hidden_reason'] == 'other_group'


def test_our_group_whole_group_and_no_group_rows_untouched():
    keep = [
        _ev('Pre-K Transition — Group A (8:45–10:00am)'),
        _ev('Pre-K Transition – Group A & B (shortened day, no lunch)'),
        _ev('Pre-K Transition — Whole Group (8:45–11:00am)'),
        _ev('Pre-K Transition – Lunch for everyone'),
        _ev('School closed — Yom Kippur'),
    ]
    res = _results(events=[dict(e) for e in keep])
    counts = gs.apply_group_scope(res, [SPECIMEN_EMAIL])
    assert counts == {'hidden': 0, 'reframed': 0}
    assert res['events'] == keep


def test_no_family_group_in_body_is_a_noop():
    email = dict(SPECIMEN_EMAIL,
                 body='Schedules attached for Group A and Group B.')
    res = _results(events=[_ev('Lunch for Group B only')])
    counts = gs.apply_group_scope(res, [email])
    assert counts == {'hidden': 0, 'reframed': 0}
    assert res['events'][0]['title'] == 'Lunch for Group B only'


def test_rows_from_other_emails_are_never_scoped():
    # The family-group fact only scopes rows born from THAT email.
    other = _ev('Soccer — Group B practice', gid='some-other-email')
    res = _results(events=[other])
    counts = gs.apply_group_scope(res, [SPECIMEN_EMAIL])
    assert counts == {'hidden': 0, 'reframed': 0}
    assert res['events'] == [other]


def test_fail_open_on_bad_rows():
    res = _results(events=[None, 'not-a-dict', _ev('Group B only lunch')])
    # Must not raise; malformed rows are kept as-is.
    gs.apply_group_scope(res, [SPECIMEN_EMAIL])
    assert None in res['events'] and 'not-a-dict' in res['events']


# ---------------------------------------------------------------------------
# flag
# ---------------------------------------------------------------------------

def test_flag_reads_env_at_call_time(monkeypatch):
    monkeypatch.delenv('PHASE_IN_GROUP_SCOPE', raising=False)
    assert gs.group_scope_enabled() is False
    monkeypatch.setenv('PHASE_IN_GROUP_SCOPE', 'garbage')
    assert gs.group_scope_enabled() is False
    monkeypatch.setenv('PHASE_IN_GROUP_SCOPE', '1')
    assert gs.group_scope_enabled() is True
