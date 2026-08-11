"""GRADE_GUARD_NAMELIST_FULL (2026-08-04) — a kid with NO grade on file must be
VISIBLE to the named-kid fail-open.

The bug: every site that builds the guard's name->grade map filtered with
`if g:`, so a grade-less kid was ABSENT from the map entirely — not present with
an empty value. `known_kid_names` is built from that map, so the fail-open at
grade_utils.py (`is_named and attributed in known_kid_names`) could not see her,
and her own rows fell through to the household grade UNION and were judged
against a SIBLING's grade. Live class: a chess-season row ("Magnus League
Tournament (Grades 7-12)") attributed to a named kid with no grade, hidden
because her sibling is in 2nd.

Why mapping to '' is the fix and not a no-op: '' does not normalize
(_normalize_grade_token('') and _normalize_grade_token_rescue('') both return
None), so the name lands in known_kid_names but NOT in norm_kid_grades or
rescue_kid_tokens. It reaches the fail-open and adds no sibling-rescue token.

Pinned here:
  - flag OFF is a real differential against the pre-fix builder over a corpus
    (identical kept/filtered, not an assertion that it "should" be)
  - the chain: flag ON with GRADE_GUARD_NAMED_FAILOPEN=0 is also identical
  - flag ON is KEEP-ONLY: no item hidden under OFF-behavior may newly hide
  - the Magnus League class flips hide -> keep, and only with the flag on
  - all four call sites actually call the helper
"""
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import pytest

from grade_utils import (apply_grade_mismatch_guard,
                         include_gradeless_kid_names)

REPO = os.path.join(os.path.dirname(__file__), '..')


def _flag_on(monkeypatch):
    monkeypatch.setenv('GRADE_GUARD_NAMELIST_FULL', '1')


def _flag_off(monkeypatch):
    monkeypatch.delenv('GRADE_GUARD_NAMELIST_FULL', raising=False)


def _kid(name, grade='', school='', legacy=None):
    return {'name': name, 'current_grade': grade, 'grade': legacy,
            'school': school}


def _reference_context(children):
    """The builder EXACTLY as the four call sites had it before this change:
    `if g:` gates BOTH the registered-grades list and the per-kid map, so a
    grade-less kid is omitted from the map."""
    reg, kid_grades = [], {}
    for c in children:
        g = (c.get('current_grade') or '').strip()
        if not g and c.get('grade') not in (None, ''):
            g = str(c.get('grade')).strip()
        if g:
            reg.append(g)
            nm = (c.get('name') or '').strip()
            if nm:
                kid_grades[nm] = g
    return reg, kid_grades


def _fixed_context(children):
    """The builder as it is now: reference, then the flag-gated namelist pass."""
    reg, kid_grades = _reference_context(children)
    include_gradeless_kid_names(kid_grades, children)
    return reg, kid_grades


# ---------------------------------------------------------------- the corpus

HOUSEHOLDS = {
    # the live shape: one kid graded, one kid with nothing on file
    'one_graded_one_blank': [_kid('Nora', '2nd grade', 'Dalton'),
                             _kid('Wren', '', 'Dalton')],
    # different schools, so a sibling rescue would be doubly wrong
    'blank_other_school': [_kid('Nora', '2nd grade', 'Dalton'),
                           _kid('Wren', '', 'Trinity')],
    # three kids, two blanks
    'three_kids_two_blank': [_kid('Nora', '5th grade', 'Dalton'),
                             _kid('Wren', '', 'Dalton'),
                             _kid('Otis', '', 'Dalton')],
    # everyone graded — the flag must change nothing at all here
    'all_graded': [_kid('Nora', '2nd grade', 'Dalton'),
                   _kid('Wren', '7th grade', 'Dalton')],
    # legacy integer grade column only
    'legacy_int': [_kid('Nora', '', 'Dalton', legacy=2),
                   _kid('Wren', '', 'Dalton')],
    # a grade the normalizer deliberately refuses (pre-K = -1)
    'unparseable_grade': [_kid('Nora', '1st grade', 'Dalton'),
                          _kid('Wren', '-1', 'Dalton')],
    # a nameless row in the roster (defensive: must not crash or add '')
    'nameless_row': [_kid('Nora', '3rd grade', 'Dalton'), _kid('', '')],
}

TITLES = [
    'Magnus League Tournament (Grades 7-12)',
    '7th Grade Placements',
    '5th Grade Celebration',
    '2nd Grade Field Trip Permission Slip',
    'Grades 3-8 Spring Concert',
    'Kindergarten Orientation',
    'School closed Monday',
    'Picture day is Thursday',
    'Senior Prom tickets on sale',
    'Middle School Curriculum Night',
]

ATTRIBUTIONS = ['Nora', 'Wren', 'Otis', 'nora', 'WREN', 'Family', 'Unknown',
                '', 'Nora,Wren', 'Wren,Otis', 'Sasha']


def _corpus_items(kind):
    field = 'title' if kind == 'event' else 'task'
    out = []
    for t in TITLES:
        for who in ATTRIBUTIONS:
            out.append({field: t, 'child_name': who, '_cid': f'{t}|{who}'})
    return out


def _run(children, items, kind, fixed):
    reg, kid_grades = (_fixed_context(children) if fixed
                       else _reference_context(children))
    kid_schools = {(c.get('name') or '').strip(): (c.get('school') or '')
                   for c in children if (c.get('name') or '').strip()}
    if not reg:
        return [i['_cid'] for i in items], []
    kept, filt = apply_grade_mismatch_guard(
        items, reg, item_kind=kind, kid_grades=kid_grades,
        kid_schools=kid_schools)
    return [i['_cid'] for i in kept], [i['_cid'] for i in filt]


# ------------------------------------------------- (1) OFF is byte-identical

@pytest.mark.parametrize('hh', sorted(HOUSEHOLDS))
@pytest.mark.parametrize('kind', ['event', 'action'])
def test_flag_off_identical_to_pre_fix_builder(hh, kind, monkeypatch):
    _flag_off(monkeypatch)
    children = HOUSEHOLDS[hh]
    ref = _run(children, _corpus_items(kind), kind, fixed=False)
    new = _run(children, _corpus_items(kind), kind, fixed=True)
    assert new == ref


def test_flag_off_helper_does_not_touch_the_map(monkeypatch):
    _flag_off(monkeypatch)
    children = HOUSEHOLDS['three_kids_two_blank']
    _, ref = _reference_context(children)
    _, new = _fixed_context(children)
    assert new == ref == {'Nora': '5th grade'}


# ------------------------------------------- (1b) the chain to the fail-open

@pytest.mark.parametrize('hh', sorted(HOUSEHOLDS))
@pytest.mark.parametrize('kind', ['event', 'action'])
def test_flag_on_but_failopen_off_is_identical(hh, kind, monkeypatch):
    # Chained: the namelist feeds nothing but the named-kid fail-open, so with
    # the parent off the new behavior must be provably unreachable.
    _flag_on(monkeypatch)
    monkeypatch.setenv('GRADE_GUARD_NAMED_FAILOPEN', '0')
    children = HOUSEHOLDS[hh]
    ref = _run(children, _corpus_items(kind), kind, fixed=False)
    new = _run(children, _corpus_items(kind), kind, fixed=True)
    assert new == ref


def test_namelist_helper_is_chained(monkeypatch):
    _flag_on(monkeypatch)
    monkeypatch.setenv('GRADE_GUARD_NAMED_FAILOPEN', 'off')
    _, kg = _fixed_context(HOUSEHOLDS['one_graded_one_blank'])
    assert kg == {'Nora': '2nd grade'}


# ---------------------------------------------------- (2) ON is keep-only

@pytest.mark.parametrize('hh', sorted(HOUSEHOLDS))
@pytest.mark.parametrize('kind', ['event', 'action'])
def test_flag_on_never_introduces_a_hide(hh, kind, monkeypatch):
    children = HOUSEHOLDS[hh]
    _flag_off(monkeypatch)
    off_kept, off_filt = _run(children, _corpus_items(kind), kind, fixed=True)
    _flag_on(monkeypatch)
    on_kept, on_filt = _run(children, _corpus_items(kind), kind, fixed=True)
    assert set(off_kept) <= set(on_kept)
    assert set(on_filt) <= set(off_filt)


def test_flag_on_actually_flips_rows(monkeypatch):
    # Not a vacuous keep-only test: the corpus must contain real flips.
    children = HOUSEHOLDS['one_graded_one_blank']
    _flag_off(monkeypatch)
    off_kept, _ = _run(children, _corpus_items('event'), 'event', fixed=True)
    _flag_on(monkeypatch)
    on_kept, _ = _run(children, _corpus_items('event'), 'event', fixed=True)
    assert len(set(on_kept) - set(off_kept)) >= 5


def test_grade_less_kid_no_longer_judged_against_a_sibling(monkeypatch):
    children = HOUSEHOLDS['one_graded_one_blank']   # Nora 2nd, Wren blank
    items = [{'title': '7th Grade Placements', 'child_name': 'Wren'}]
    _flag_off(monkeypatch)
    kept, filt = _run(children, [dict(items[0], _cid='x')], 'event', fixed=True)
    assert kept == [] and filt == ['x']
    _flag_on(monkeypatch)
    kept, filt = _run(children, [dict(items[0], _cid='x')], 'event', fixed=True)
    assert kept == ['x'] and filt == []


def test_graded_sibling_row_still_hides_with_the_flag_on(monkeypatch):
    # The guard must keep working for the kid we DO have a grade for.
    _flag_on(monkeypatch)
    children = HOUSEHOLDS['one_graded_one_blank']
    kept, filt = _run(children,
                      [{'title': '7th Grade Placements', 'child_name': 'Nora',
                        '_cid': 'n'}], 'event', fixed=True)
    assert kept == [] and filt == ['n']


def test_multi_kid_attribution_with_a_blank_kid_fails_open(monkeypatch):
    _flag_on(monkeypatch)
    children = HOUSEHOLDS['one_graded_one_blank']
    kept, filt = _run(children,
                      [{'title': '7th Grade Placements',
                        'child_name': 'Nora,Wren', '_cid': 'nw'}],
                      'event', fixed=True)
    assert kept == ['nw'] and filt == []


def test_unregistered_name_still_hides_with_the_flag_on(monkeypatch):
    # The fail-open keys on the REGISTRY, not on any name being present.
    _flag_on(monkeypatch)
    children = HOUSEHOLDS['one_graded_one_blank']
    kept, filt = _run(children,
                      [{'title': '7th Grade Placements', 'child_name': 'Sasha',
                        '_cid': 's'}], 'event', fixed=True)
    assert kept == [] and filt == ['s']


def test_blank_kid_adds_no_sibling_rescue_token(monkeypatch):
    # '' must not become a rescue token: an unattributed out-of-grade row must
    # not be reattributed onto the grade-less kid.
    _flag_on(monkeypatch)
    children = HOUSEHOLDS['one_graded_one_blank']
    items = [{'title': '7th Grade Placements', 'child_name': 'Family',
              '_cid': 'f'}]
    kept, filt = _run(children, items, 'event', fixed=True)
    assert kept == [] and filt == ['f']
    assert (items[0].get('child_name') or '') == 'Family'


# ------------------------------------- (3) the real-world class, pinned

MAGNUS = 'Magnus League Tournament (Grades 7-12)'


def test_magnus_league_class(monkeypatch):
    """Synthetic model of the live Continental Chess / Magnus League specimens:
    a chess-season row naming a specific kid who has no grade on file, hidden
    because a sibling's grade is the only one we hold."""
    children = [_kid('Wren', '', 'Dalton'), _kid('Nora', '2nd grade', 'Dalton')]
    row = {'title': MAGNUS, 'child_name': 'Wren', '_cid': 'magnus'}

    _flag_off(monkeypatch)
    kept, filt = _run(children, [dict(row)], 'event', fixed=True)
    assert kept == [] and filt == ['magnus'], 'pre-fix behavior must still hide'

    _flag_on(monkeypatch)
    kept, filt = _run(children, [dict(row)], 'event', fixed=True)
    assert kept == ['magnus'] and filt == []


def test_magnus_league_as_action(monkeypatch):
    children = [_kid('Wren', '', 'Dalton'), _kid('Nora', '2nd grade', 'Dalton')]
    row = {'task': f'Register for {MAGNUS}', 'child_name': 'Wren',
           '_cid': 'magnus-a'}
    _flag_off(monkeypatch)
    assert _run(children, [dict(row)], 'action', fixed=True)[1] == ['magnus-a']
    _flag_on(monkeypatch)
    assert _run(children, [dict(row)], 'action', fixed=True)[0] == ['magnus-a']


# ------------------------------------------- (4) the call sites are wired

@pytest.mark.parametrize('path,count', [
    ('claude_parser.py', 2),    # 6b pre-attribution + 6d per-kid refinement
    ('main.py', 1),             # canonical assembly
    ('web_server.py', 1),       # _grade_regrade_context (admin replay)
    ('digest_sender.py', 1),    # today safety-net (missed 2026-08-04, fixed 2026-08-11)
])
def test_every_call_site_uses_the_helper(path, count):
    src = open(os.path.join(REPO, path), encoding='utf-8').read()
    calls = len(re.findall(r'include_gradeless_kid_names\(', src))
    assert calls == count, f'{path}: {calls} call(s), expected {count}'
    assert re.search(r'import [^\n]*include_gradeless_kid_names|'
                     r'include_gradeless_kid_names,?\s*\n', src)


def test_regrade_context_call_site(monkeypatch):
    import web_server
    children = [{'name': 'Wren', 'current_grade': '', 'grade': None,
                 'school': 'Dalton'},
                {'name': 'Nora', 'current_grade': '2nd grade', 'grade': None,
                 'school': 'Dalton'}]
    _flag_off(monkeypatch)
    reg, kg, ks, meta = web_server._grade_regrade_context(children)
    assert kg == {'Nora': '2nd grade'}
    _flag_on(monkeypatch)
    reg, kg, ks, meta = web_server._grade_regrade_context(children)
    assert kg == {'Nora': '2nd grade', 'Wren': ''}
    assert reg == ['2nd grade']
    assert set(ks) == {'Nora', 'Wren'}
