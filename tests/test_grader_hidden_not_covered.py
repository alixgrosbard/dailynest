"""A row the pre-send checker hid must not count as "the letter has this."

compare() matches greedily one-to-one on titles. Before this flag, a
checker-hidden 2.0 row still consumed the stored 1.0 item at the
compare() step, so the miss never reached `only_in_pipeline`, no miss
was recorded, and the family graded a silent PASS while the parent
never saw the row. GRADER_HIDDEN_NOT_COVERED filters checker-hidden
rows out of compare()'s input in score_cutover only, so the miss is
seen — and CHAINED to CUTOVER_REPAIR_VISIBLE_COVERAGE (PR #188) so the
now-visible miss can actually be repaired instead of becoming an
un-fixable fail.

Single-copy pipeline fixtures throughout (not PR #188's twins) — that
is the whole point: this is the case one stored copy, one hidden 2.0
copy, where compare() used to swallow the miss outright, before the
leftover-twin visible-coverage check (score_cutover ~lines 337-348)
ever got a chance to run.

Offline. Injected results. No network. Fixture style follows
tests/test_cutover_repair_coverage.py.
"""

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import oneshot_cutover
import oneshot_digest


AS_OF = '2026-08-14'
DAY = '2026-08-17'
TITLE = 'Soccer practice Jack'
CHILDREN = [{'name': 'Jack'}]
HIDE_FLAGS = [{
    'cls': 'marketing',
    'action': 'hide',
    'idx': 0,
    '_resolved': True,
}]


@pytest.fixture(autouse=True)
def _clear_flags(monkeypatch):
    monkeypatch.delenv('CUTOVER_REPAIR_VISIBLE_COVERAGE', raising=False)
    monkeypatch.delenv('GRADER_HIDDEN_NOT_COVERED', raising=False)


def _kid_event():
    return {'title': TITLE, 'date': DAY, 'child': 'Jack'}


def _pipeline_single():
    """1.0 stored the named-kid event exactly once — the silent-pass
    case. (PR #188's twin case is covered separately, case 7 below.)"""
    return {'events': [_kid_event()], 'action_items': []}


def _pipeline_twins():
    """PR #188's leftover-twin case, reused here to guard the interaction."""
    return {'events': [_kid_event(), _kid_event()], 'action_items': []}


def _oneshot_hidden():
    """2.0 wrote the same row and the checker hid it before send."""
    return {
        'events': [dict(_kid_event(), _check_hidden=True)],
        'action_items': [],
        '_check_flags': list(HIDE_FLAGS),
    }


def _oneshot_visible():
    """2.0 wrote the same row and it is not hidden."""
    return {'events': [_kid_event()], 'action_items': []}


def _oneshot_store_floor():
    """A conserved/store-floor row plus a title-matching (unresolved)
    hide flag. _is_store_floor must exempt it from the new filter same
    as it already exempts it from _row_is_hidden elsewhere."""
    return {
        'events': [dict(_kid_event(), _conserved=True)],
        'action_items': [],
        '_check_flags': [{'cls': 'marketing', 'action': 'hide',
                          'title': TITLE}],
    }


def _score(oneshot, pipeline=None, flags=None):
    return oneshot_cutover.score_cutover(
        pipeline or _pipeline_single(), oneshot,
        children=CHILDREN, flags=flags, as_of=AS_OF)


# --------------------------------------------------------------- case 1

def test_off_is_byte_identical():
    """Both flags unset: today's behavior. compare() still swallows the
    hidden row, no miss is recorded, the family reads pass."""
    grade = _score(_oneshot_hidden(), flags=HIDE_FLAGS)
    assert grade['verdict'] == 'pass'
    assert grade['missed'] == []


# --------------------------------------------------------------- case 2

def test_repair_flag_alone_changes_nothing(monkeypatch):
    """CUTOVER_REPAIR_VISIBLE_COVERAGE=1 alone does not touch compare()'s
    input — this bug lives entirely at the compare() call site, not in
    repair. Still a silent pass."""
    monkeypatch.setenv('CUTOVER_REPAIR_VISIBLE_COVERAGE', '1')
    grade = _score(_oneshot_hidden(), flags=HIDE_FLAGS)
    assert grade['verdict'] == 'pass'
    assert grade['missed'] == []


# --------------------------------------------------------------- case 3

def test_new_flag_alone_is_inert(monkeypatch):
    """GRADER_HIDDEN_NOT_COVERED=1 with the repair flag OFF: the chain
    refuses (safety property — see the plan's Sequencing section), so
    the filter never runs and the silent pass is unchanged."""
    monkeypatch.setenv('GRADER_HIDDEN_NOT_COVERED', '1')
    assert oneshot_cutover.grader_hidden_not_covered_enabled() is False
    grade = _score(_oneshot_hidden(), flags=HIDE_FLAGS)
    assert grade['verdict'] == 'pass'
    assert grade['missed'] == []


# --------------------------------------------------------------- case 4

def test_both_on_miss_is_seen_and_repaired(temp_db, monkeypatch):
    """The case that proves the fix: both flags on, the miss is seen at
    compare(), and grade_user's own repair pass copies the row back in
    so the family moves AND the parent sees the line."""
    monkeypatch.setenv('CUTOVER_REPAIR_VISIBLE_COVERAGE', '1')
    monkeypatch.setenv('GRADER_HIDDEN_NOT_COVERED', '1')
    monkeypatch.setenv('ONESHOT_DIGEST_ENABLED', '1')
    assert oneshot_cutover.grader_hidden_not_covered_enabled() is True

    oneshot = _oneshot_hidden()
    grade = _score(oneshot, flags=HIDE_FLAGS)
    assert grade['verdict'] == 'fail'
    assert any(oneshot_digest._titles_match(m.get('title') or '', TITLE)
               for m in grade['missed'])

    uid = temp_db.create_user('joshgold@gmail.com', 'g-j', 'Josh Gold')
    temp_db.add_child(uid, 'Jack')
    user = temp_db.get_user(uid)
    out = oneshot_cutover.grade_user(
        temp_db, user, persist_grade=False, as_of=AS_OF,
        oneshot_result=oneshot,
        pipeline_parsed=_pipeline_single())
    assert out['verdict'] == 'pass'
    assert out.get('repaired') == [TITLE]
    assert any('copied' in r and 'kept them' in r
               for r in (out.get('reasons') or []))

    repaired, added = oneshot_cutover.repair_cutover_misses(
        oneshot, _pipeline_single(), grade['missed'],
        children=CHILDREN, as_of=AS_OF, flags=oneshot.get('_check_flags'))
    assert added == [TITLE]
    copied = [e for e in (repaired.get('coming_up') or [])
              if oneshot_digest._titles_match(e.get('title') or '', TITLE)]
    assert copied and copied[0].get('_from_store') is True
    assert oneshot_digest._row_is_hidden(
        copied[0], 'event', HIDE_FLAGS) is False


# --------------------------------------------------------------- case 5

def test_visible_row_still_covers(monkeypatch):
    """A visible 2.0 row (never hidden) still satisfies the stored item
    with both flags on — no miss, no repair, no duplicate."""
    monkeypatch.setenv('CUTOVER_REPAIR_VISIBLE_COVERAGE', '1')
    monkeypatch.setenv('GRADER_HIDDEN_NOT_COVERED', '1')
    oneshot = _oneshot_visible()
    grade = _score(oneshot)
    assert grade['verdict'] == 'pass'
    assert grade['missed'] == []
    repaired, added = oneshot_cutover.repair_cutover_misses(
        oneshot, _pipeline_single(), grade['missed'],
        children=CHILDREN, as_of=AS_OF)
    assert added == []
    coming = repaired.get('coming_up') or []
    assert not any(e.get('_from_store') for e in coming)


# --------------------------------------------------------------- case 6

def test_store_floor_row_is_never_filtered(monkeypatch):
    """A _conserved store-floor row is exempt from the new compare()
    filter the same way it is exempt from _row_is_hidden everywhere
    else — a title-matching hide flag must not make it disappear from
    coverage."""
    monkeypatch.setenv('CUTOVER_REPAIR_VISIBLE_COVERAGE', '1')
    monkeypatch.setenv('GRADER_HIDDEN_NOT_COVERED', '1')
    oneshot = _oneshot_store_floor()
    row = oneshot['events'][0]
    assert oneshot_digest._row_is_hidden(
        row, 'event', oneshot['_check_flags']) is False
    grade = _score(oneshot, flags=oneshot['_check_flags'])
    assert grade['verdict'] == 'pass'
    assert grade['missed'] == []


# --------------------------------------------------------------- case 7

def test_leftover_twin_case_still_behaves(monkeypatch):
    """PR #188's case (1.0 stored the same line twice, 2.0 wrote it once
    and hid it) still produces exactly one miss and one repaired copy
    with both flags on — the two fixes must not double-count."""
    monkeypatch.setenv('CUTOVER_REPAIR_VISIBLE_COVERAGE', '1')
    monkeypatch.setenv('GRADER_HIDDEN_NOT_COVERED', '1')
    oneshot = _oneshot_hidden()
    pipeline = _pipeline_twins()
    grade = _score(oneshot, pipeline=pipeline, flags=HIDE_FLAGS)
    assert grade['verdict'] == 'fail'
    assert len(grade['missed']) == 1
    repaired, added = oneshot_cutover.repair_cutover_misses(
        oneshot, pipeline, grade['missed'],
        children=CHILDREN, as_of=AS_OF, flags=oneshot.get('_check_flags'))
    assert added == [TITLE]
    coming = repaired.get('coming_up') or []
    copies = [e for e in coming
              if oneshot_digest._titles_match(e.get('title') or '', TITLE)]
    assert len(copies) == 1
