"""Phase-in GROUP SCOPING unit tests (group_scope.py, flag
PHASE_IN_GROUP_SCOPE — September fall-readiness, phase-in defect 1).

The specimen: body says "Your child is in *GROUP A.*", yet production
emitted "Pre-K Transition – Lunch for Group B only" for this family.

Contract pinned here (hide-only, NO reframe):
  * Every exclusively-other-group row (events AND actions) is HIDDEN
    recoverably — hidden_reason AND _filter_reason = 'other_group' (the
    latter is the key main.py's persistence loop writes to the DB).
  * There is deliberately NO reframe path. Principal review reproduced
    inputs where a generated complement inverted meaning ("No lunch for
    Group B only" -> "No no lunch for Group A", while Group A actually HAS
    lunch). Those inputs are pinned below as HIDE outcomes.
  * Whole-group / multi-group / no-group / our-group rows are NEVER touched.
  * No family-group statement, or an ambiguous one -> the pass is a no-op.
  * Medical "groups" ("Group A strep", "blood group A") are not cohorts.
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


def test_mentioned_groups_medical_contexts_are_not_cohorts():
    # School health notices mention Group A strep; blood groups exist too.
    assert gs.mentioned_groups('Group A strep is going around the '
                               'classroom') == (set(), False)
    assert gs.mentioned_groups('a confirmed case of group A '
                               'streptococcus') == (set(), False)
    assert gs.mentioned_groups('donors with blood group A') == (set(), False)
    # ...but a real cohort mention elsewhere in the text still counts.
    assert gs.mentioned_groups('Group B families: a Group A strep case was '
                               'reported')[0] == {'B'}


# ---------------------------------------------------------------------------
# apply_group_scope
# ---------------------------------------------------------------------------

def _results(events=None, actions=None):
    return {'events': list(events or []), 'action_items': list(actions or []),
            'schedule_changes': [], 'items_to_bring': []}


def _ev(title, date='2026-09-15', gid=SPECIMEN_EMAIL['id']):
    return {'title': title, 'date': date, 'child': 'Lucie', 'gmail_id': gid}


def _assert_hidden(res, kind, title_frag):
    rows = res.get(kind) or []
    assert len(rows) == 1
    row = rows[0]
    assert row['hidden_reason'] == 'other_group'
    # THE key main.py's hidden-row persistence loop actually reads when it
    # writes the reason to the DB — without it rows persist as 'unknown'
    # and no recurrence check could ever find them.
    assert row['_filter_reason'] == 'other_group'
    assert title_frag in (row.get('title') or row.get('task') or '')


def test_other_group_timed_row_is_hidden_recoverably():
    res = _results(events=[
        _ev('Pre-K Transition — Group B (10:30–11:45am)'),
        _ev('Pre-K Transition — Group A (8:45–12:00pm)'),
    ])
    counts = gs.apply_group_scope(res, [SPECIMEN_EMAIL])
    assert counts == {'hidden': 1}
    assert [e['title'] for e in res['events']] == \
        ['Pre-K Transition — Group A (8:45–12:00pm)']
    _assert_hidden(res, '_hidden_events', 'Group B')


def test_specimen_lunch_only_row_is_hidden_not_rewritten():
    """The specimen row. Hide with the original text intact — never
    generate a complement sentence."""
    res = _results(events=[_ev('Pre-K Transition – Lunch for Group B only')])
    counts = gs.apply_group_scope(res, [SPECIMEN_EMAIL])
    assert counts == {'hidden': 1}
    assert res['events'] == []
    _assert_hidden(res, '_hidden_events', 'Lunch for Group B only')


def test_negated_input_hides_verbatim_never_inverts():
    """The principal-review reproduction: a blind complement would emit
    'No no lunch for Group A' — broken AND inverted (Group A actually HAS
    lunch). The row must hide with its original text untouched."""
    res = _results(events=[_ev('No lunch for Group B only')])
    counts = gs.apply_group_scope(res, [SPECIMEN_EMAIL])
    assert counts == {'hidden': 1}
    assert res['events'] == []
    _assert_hidden(res, '_hidden_events', 'No lunch for Group B only')
    assert 'No no' not in res['_hidden_events'][0]['title']


def test_verb_led_instruction_hides_verbatim():
    """'Pack lunch for Group B only' must never become 'No pack lunch...'."""
    res = _results(actions=[
        {'task': 'Pack lunch for Group B only', 'child': 'Lucie',
         'gmail_id': SPECIMEN_EMAIL['id']}])
    counts = gs.apply_group_scope(res, [SPECIMEN_EMAIL])
    assert counts == {'hidden': 1}
    assert res['action_items'] == []
    _assert_hidden(res, '_hidden_actions', 'Pack lunch for Group B only')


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
    assert counts == {'hidden': 0}
    assert res['events'] == keep


def test_medical_group_mention_never_scopes_a_row():
    # A strep notice must not be hidden as "Group A's row" for a Group B
    # family.
    email = dict(SPECIMEN_EMAIL, body='Your child is in GROUP B.')
    res = _results(events=[_ev('Group A strep case reported in Pre-K')])
    counts = gs.apply_group_scope(res, [email])
    assert counts == {'hidden': 0}
    assert len(res['events']) == 1


def test_no_family_group_in_body_is_a_noop():
    email = dict(SPECIMEN_EMAIL,
                 body='Schedules attached for Group A and Group B.')
    res = _results(events=[_ev('Lunch for Group B only')])
    counts = gs.apply_group_scope(res, [email])
    assert counts == {'hidden': 0}
    assert res['events'][0]['title'] == 'Lunch for Group B only'


def test_rows_from_other_emails_are_never_scoped():
    # The family-group fact only scopes rows born from THAT email.
    other = _ev('Soccer — Group B practice', gid='some-other-email')
    res = _results(events=[other])
    counts = gs.apply_group_scope(res, [SPECIMEN_EMAIL])
    assert counts == {'hidden': 0}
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
