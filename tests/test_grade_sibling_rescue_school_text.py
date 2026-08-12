"""GRADE_SIBLING_RESCUE_SCHOOL_TEXT (2026-08-11) — the digit-grade sibling
rescue's same-school proof compares the SIBLING's registered school to the
WRONGLY-ATTRIBUTED kid's registered school, not to the school the item's own
text actually names. That holds for a 2-kid, 1-school family (the Samantha
R. anchor this protection was built for) but breaks for a family spread
across several schools by grade.

Live class (Morgan Sartin): "Meet the Teacher at Durham Intermediate School
(5th Grade / 6th Grade)" was attributed to Harrison (8th grade, Carroll
Middle School). His 6th-grade sibling Brady is registered at Durham
Intermediate School — the school named IN THE TITLE — but the rescue never
fired, because Harrison's own school doesn't match Brady's. The item hid
instead of routing to the kid it obviously names.

The match itself (_school_named_in_text, grade_utils.py) is a literal,
normalized substring check of the sibling's FULL registered school name --
not a keyword/token heuristic. Two token-based versions were tried first
(bag-of-words containment, then near-adjacency with a gap tolerance) and
each had a real false-positive class where ordinary words coincidentally
satisfied the check without the text actually naming the school ("Lake
Forest School" matching unrelated outdoor-activity prose). Requiring the
complete name, in order, closed that with materially less code.

Pinned here:
  - flag OFF is byte-identical to the pre-fix _rescuable
  - flag ON is KEEP-ONLY: no item hidden under OFF-behavior may newly hide
  - the Morgan Sartin class flips hide -> keep, and only with the flag on
  - the Samantha R. anchor (no school named in the item's own text) still
    hides with the flag ON — this is additive, not a replacement
  - a short/generic school name (e.g. "PS 6") cannot qualify on its own
  - two ordinary words that happen to land near each other in unrelated
    prose cannot false-match (the exact adversarial case dn-redteam found
    against the earlier token-based version)
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import pytest

from grade_utils import apply_grade_mismatch_guard


def _flag_on(monkeypatch):
    monkeypatch.setenv('GRADE_SIBLING_RESCUE_SCHOOL_TEXT', '1')


def _flag_off(monkeypatch):
    monkeypatch.delenv('GRADE_SIBLING_RESCUE_SCHOOL_TEXT', raising=False)


def _kid(name, grade, school):
    return {'name': name, 'current_grade': grade, 'grade': None,
            'school': school}


def _context(children):
    reg = [c['current_grade'] for c in children if c.get('current_grade')]
    kid_grades = {c['name']: c['current_grade'] for c in children
                  if c.get('current_grade')}
    kid_schools = {c['name']: c.get('school') or '' for c in children}
    return reg, kid_grades, kid_schools


def _run(children, items, kind='event'):
    reg, kid_grades, kid_schools = _context(children)
    kept, filt = apply_grade_mismatch_guard(
        items, reg, item_kind=kind, kid_grades=kid_grades,
        kid_schools=kid_schools)
    return kept, filt


# ---------------------------------------------------- the real-world class

MULTI_SCHOOL_FAMILY = [
    _kid('Harrison', '8th grade', 'Carroll Middle School'),
    _kid('Brady', '6th grade', 'Durham Intermediate School'),
    _kid('Cash', 'kindergarten', 'Johnson Elementary School'),
]

MEET_THE_TEACHER = ('Meet the Teacher at Durham Intermediate School '
                     '(5th Grade: 12:30-1:30 PM / 6th Grade: 2-3 PM)')


def test_morgan_sartin_class_flips_hide_to_keep(monkeypatch):
    row = {'title': MEET_THE_TEACHER, 'child_name': 'Harrison'}

    _flag_off(monkeypatch)
    kept, filt = _run(MULTI_SCHOOL_FAMILY, [dict(row)])
    assert kept == [] and len(filt) == 1, 'pre-fix behavior must still hide'

    _flag_on(monkeypatch)
    kept, filt = _run(MULTI_SCHOOL_FAMILY, [dict(row)])
    assert filt == []
    assert len(kept) == 1
    assert kept[0]['child_name'] == 'Brady'
    assert kept[0]['_routing_source'] == 'grade_sibling_rescue'


def test_morgan_sartin_class_as_action(monkeypatch):
    row = {'task': f'Attend {MEET_THE_TEACHER}', 'child_name': 'Harrison'}
    _flag_on(monkeypatch)
    kept, filt = _run(MULTI_SCHOOL_FAMILY, [dict(row)], kind='action')
    assert filt == []
    assert kept[0]['child_name'] == 'Brady'


# ----------------------------------------------- the Samantha R. anchor holds

SAMANTHA_R_FAMILY = [
    _kid('Benny', '2nd grade', 'Dalton School'),
    _kid('Addie', '1st grade', 'ECFS'),
]


def test_samantha_r_anchor_still_hides_with_flag_on(monkeypatch):
    # A generic "1st Grade" notice that names no school in its own text must
    # NOT hop to Addie just because her grade happens to match — this flag
    # is additive textual evidence, not a relaxation of the existing rule.
    _flag_on(monkeypatch)
    row = {'title': '1st Grade Family Picnic', 'child_name': 'Benny'}
    kept, filt = _run(SAMANTHA_R_FAMILY, [dict(row)])
    assert kept == [] and len(filt) == 1


def test_samantha_r_anchor_hides_the_same_with_flag_off(monkeypatch):
    _flag_off(monkeypatch)
    row = {'title': '1st Grade Family Picnic', 'child_name': 'Benny'}
    kept, filt = _run(SAMANTHA_R_FAMILY, [dict(row)])
    assert kept == [] and len(filt) == 1


def test_same_school_path_is_unaffected_by_the_flag(monkeypatch):
    # The pre-existing sib_school == attributed_school path must keep firing
    # on its own regardless of this flag's state.
    children = [_kid('Nora', '2nd grade', 'Dalton School'),
                _kid('Wren', '7th grade', 'Dalton School')]
    row = {'title': '7th Grade Placements', 'child_name': 'Nora'}
    for on in (False, True):
        (_flag_on if on else _flag_off)(monkeypatch)
        kept, filt = _run(children, [dict(row)])
        assert filt == []
        assert kept[0]['child_name'] == 'Wren'


# --------------------------------------------------------- false-match guard

def test_short_generic_school_token_does_not_false_match(monkeypatch):
    # A one-word, short/generic school name must not match on a coincidental
    # substring in unrelated title text.
    _flag_on(monkeypatch)
    children = [_kid('Harrison', '8th grade', 'Carroll Middle School'),
                _kid('Ivy', '3rd grade', 'PS 6')]
    row = {'title': 'Register for the 3rd Grade Fall Trip', 'child_name': 'Harrison'}
    kept, filt = _run(children, [dict(row)])
    # PS 6's distinctive token is '6' alone -> fewer than 2 tokens, so the
    # text-match path can never fire for this sibling.
    assert kept == [] and len(filt) == 1


def test_two_scattered_common_words_do_not_false_match(monkeypatch):
    # dn-redteam finding, 2026-08-11 (second pass): requiring >=2 tokens
    # closes the single-word class but not this one -- two ORDINARY words
    # can co-occur in unrelated prose by chance too. "Lake Forest School"
    # -> {'lake', 'forest'}, both common English words. Reproduced exactly
    # as the redteam agent found it: the words appear in the text but
    # scattered across unrelated prose, not naming the school.
    _flag_on(monkeypatch)
    children = [_kid('Harrison', '8th grade', 'Carroll Middle School'),
                _kid('Ivy', '3rd grade', 'Lake Forest School')]
    row = {'title': ('Please pack for the field trip: bring a jacket, we '
                     'will hike near the lake and through the forest trail '
                     'for the 3rd Grade Fall Trip'),
           'child_name': 'Harrison'}
    kept, filt = _run(children, [dict(row)])
    assert kept == [] and len(filt) == 1


def test_school_name_as_a_real_phrase_still_matches(monkeypatch):
    # The fix must not overcorrect into requiring zero gap: a school name
    # can carry its own short connector word between distinctive parts
    # ("Saint John [the] Baptist"), and that must still rescue.
    _flag_on(monkeypatch)
    children = [_kid('Harrison', '8th grade', 'Carroll Middle School'),
                _kid('Theo', '4th grade', 'Saint John the Baptist School')]
    row = {'title': 'Saint John the Baptist School Fall Festival (4th Grade)',
           'child_name': 'Harrison'}
    kept, filt = _run(children, [dict(row)])
    assert filt == []
    assert kept[0]['child_name'] == 'Theo'


def test_single_common_word_school_name_does_not_false_match(monkeypatch):
    # dn-principal red-team finding, 2026-08-11: a single-word school name
    # can BE an ordinary English word. "Central School" -> {'central'} is
    # ONE distinctive token, and requiring only "one token >=4 chars" (the
    # attribution_rules._match_school bar) would let ANY unrelated title
    # containing the word "central" satisfy "all tokens present" and
    # wrongly reassign a kid -- the exact cross-kid hop the Samantha R.
    # guard exists to prevent. Two distinct tokens are required instead.
    _flag_on(monkeypatch)
    children = [_kid('Harrison', '8th grade', 'Carroll Middle School'),
                _kid('Ivy', '3rd grade', 'Central School')]
    row = {'title': 'Please use the central entrance for the 3rd Grade Fall Trip',
           'child_name': 'Harrison'}
    kept, filt = _run(children, [dict(row)])
    assert kept == [] and len(filt) == 1


def test_entry_level_rescue_unaffected_by_the_flag(monkeypatch):
    # Entry-level rescue (pre-K/K) already rescues unconditionally and must
    # not be touched by this flag either way.
    children = [_kid('Nora', '2nd grade', 'Dalton School'),
                _kid('Wren', 'kindergarten', 'Trinity')]
    row = {'title': 'Kindergarten Orientation', 'child_name': 'Nora'}
    for on in (False, True):
        (_flag_on if on else _flag_off)(monkeypatch)
        kept, filt = _run(children, [dict(row)])
        assert filt == []
        assert kept[0]['child_name'] == 'Wren'
