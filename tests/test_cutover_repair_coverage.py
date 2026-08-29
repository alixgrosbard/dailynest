"""Cutover repair measures coverage from visible rows only.

The grader already skips checker-hidden rows when asking "does the
letter have this kid item?" Repair used to count those hidden rows as
coverage, so it refused to copy the item back and the family parked.

A single hidden same-title row is NOT this bug: compare() already
treats that title as present, so the grader never calls it a miss.
The stuck case is a leftover twin — 1.0 stored the line twice, 2.0
wrote it once and hid it. compare() consumes one twin; the leftover
is a miss; hidden-row coverage then blocks the copy-back.

Offline. Injected results. No network.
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
def _clear_repair_flag(monkeypatch):
    monkeypatch.delenv('CUTOVER_REPAIR_VISIBLE_COVERAGE', raising=False)


def _kid_event():
    return {'title': TITLE, 'date': DAY, 'child': 'Jack'}


def _pipeline_twins():
    """1.0 stored the same named-kid event twice (the leftover-twin class)."""
    return {'events': [_kid_event(), _kid_event()], 'action_items': []}


def _oneshot_hidden():
    return {
        'events': [dict(_kid_event(), _check_hidden=True)],
        'action_items': [],
        '_check_flags': list(HIDE_FLAGS),
    }


def _score(oneshot, pipeline=None, flags=None):
    return oneshot_cutover.score_cutover(
        pipeline or _pipeline_twins(), oneshot,
        children=CHILDREN, flags=flags, as_of=AS_OF)


def test_grader_hidden_twin_is_a_miss():
    """Guards the Josh visible-only coverage: a hidden 2.0 row does not
    cover the leftover 1.0 twin the parent still will not see."""
    grade = _score(_oneshot_hidden(), flags=HIDE_FLAGS)
    assert grade['verdict'] == 'fail'
    assert any(oneshot_digest._titles_match(m.get('title') or '', TITLE)
               for m in grade['missed'])


def test_off_repair_skips_hidden_cover(monkeypatch):
    monkeypatch.delenv('CUTOVER_REPAIR_VISIBLE_COVERAGE', raising=False)
    oneshot = _oneshot_hidden()
    grade = _score(oneshot, flags=HIDE_FLAGS)
    repaired, added = oneshot_cutover.repair_cutover_misses(
        oneshot, _pipeline_twins(), grade['missed'],
        children=CHILDREN, as_of=AS_OF,
        flags=oneshot.get('_check_flags'))
    assert added == []
    assert oneshot_cutover.repair_visible_coverage_enabled() is False


def test_off_grade_user_stays_fail(temp_db, monkeypatch):
    monkeypatch.delenv('CUTOVER_REPAIR_VISIBLE_COVERAGE', raising=False)
    monkeypatch.setenv('ONESHOT_DIGEST_ENABLED', '1')
    uid = temp_db.create_user('joshgold@gmail.com', 'g-j', 'Josh Gold')
    temp_db.add_child(uid, 'Jack')
    user = temp_db.get_user(uid)
    grade = oneshot_cutover.grade_user(
        temp_db, user, persist_grade=False, as_of=AS_OF,
        oneshot_result=_oneshot_hidden(),
        pipeline_parsed=_pipeline_twins())
    assert grade['verdict'] == 'fail'
    assert not grade.get('repaired')


def test_on_repair_copies_and_grade_user_passes(temp_db, monkeypatch):
    monkeypatch.setenv('CUTOVER_REPAIR_VISIBLE_COVERAGE', '1')
    monkeypatch.setenv('ONESHOT_DIGEST_ENABLED', '1')
    oneshot = _oneshot_hidden()
    grade = _score(oneshot, flags=HIDE_FLAGS)
    repaired, added = oneshot_cutover.repair_cutover_misses(
        oneshot, _pipeline_twins(), grade['missed'],
        children=CHILDREN, as_of=AS_OF,
        flags=oneshot.get('_check_flags'))
    assert added == [TITLE]
    copied = [e for e in (repaired.get('coming_up') or [])
              if oneshot_digest._titles_match(e.get('title') or '', TITLE)]
    assert copied and copied[0].get('_from_store') is True

    uid = temp_db.create_user('joshgold@gmail.com', 'g-j', 'Josh Gold')
    temp_db.add_child(uid, 'Jack')
    user = temp_db.get_user(uid)
    out = oneshot_cutover.grade_user(
        temp_db, user, persist_grade=False, as_of=AS_OF,
        oneshot_result=_oneshot_hidden(),
        pipeline_parsed=_pipeline_twins())
    assert out['verdict'] == 'pass'
    assert out.get('repaired') == [TITLE]
    assert any('copied' in r and 'kept them' in r
               for r in (out.get('reasons') or []))


def test_repaired_row_cannot_be_rehidden(monkeypatch):
    monkeypatch.setenv('CUTOVER_REPAIR_VISIBLE_COVERAGE', '1')
    oneshot = _oneshot_hidden()
    grade = _score(oneshot, flags=HIDE_FLAGS)
    repaired, added = oneshot_cutover.repair_cutover_misses(
        oneshot, _pipeline_twins(), grade['missed'],
        children=CHILDREN, as_of=AS_OF,
        flags=oneshot.get('_check_flags'))
    assert added == [TITLE]
    copied = [e for e in (repaired.get('coming_up') or [])
              if e.get('_from_store')][0]
    title_hide = [{'action': 'hide', 'title': TITLE, 'cls': 'marketing'}]
    assert oneshot_digest._row_is_hidden(copied, 'event', title_hide) is False


def test_visible_cover_does_not_duplicate(monkeypatch):
    monkeypatch.setenv('CUTOVER_REPAIR_VISIBLE_COVERAGE', '1')
    oneshot = {
        'events': [_kid_event()],
        'action_items': [],
    }
    grade = _score(oneshot)
    assert grade['verdict'] != 'fail' or not grade.get('missed')
    forced = [{
        'kind': 'event',
        'title': TITLE,
        'child': 'Jack',
        'date': DAY,
    }]
    repaired, added = oneshot_cutover.repair_cutover_misses(
        oneshot, _pipeline_twins(), forced,
        children=CHILDREN, as_of=AS_OF)
    assert added == []
    coming = repaired.get('coming_up') or []
    assert not any(e.get('_from_store') for e in coming)


def test_on_does_not_repair_a_crashed_letter(monkeypatch):
    monkeypatch.setenv('CUTOVER_REPAIR_VISIBLE_COVERAGE', '1')
    crashed = {'error': 'timeout', 'events': [], 'action_items': []}
    repaired, added = oneshot_cutover.repair_cutover_misses(
        crashed, _pipeline_twins(), [{
            'kind': 'event', 'title': TITLE, 'child': 'Jack', 'date': DAY,
        }],
        children=CHILDREN, as_of=AS_OF)
    assert added == []
    assert repaired.get('error') == 'timeout'
    grade = oneshot_cutover.score_cutover(
        _pipeline_twins(), crashed, children=CHILDREN, as_of=AS_OF)
    assert grade['verdict'] == 'fail'
    assert grade.get('error')
