"""COLLECTIVE-KID PHRASE expansion (2026-07-10, karyn.marciniak spot-check).

A collective phrase in the SOURCE ('the girls' / 'the boys' / 'the kids' /
'both' / 'all three') that is the operative subject means ALL the household's
kids, not the one the parser happened to tag. Flag COLLECTIVE_KIDS_EXPANSION,
default OFF; the helper is pure/deterministic (caller owns the flag), so these
tests drive the helper directly.

Anchor: 'Babysitting with Dahlia' tagged Etta only; source said 'Dahlia to
babysit THE GIRLS from 1pm to 6pm' -> should be Etta,Hazel.
"""
from attribution_rules import (
    apply_collective_kids_expansion, _collective_phrase_present,
)

KARYN_KIDS = [{'name': 'Etta'}, {'name': 'Hazel'}]  # roster order Etta, Hazel


def _ev(title, child, gid='m1'):
    return {'title': title, 'child_name': child, 'gmail_id': gid,
            'source_email_id': gid}


def test_dahlia_the_girls_expands_to_both(monkeypatch):
    pd = {'events': [_ev('Babysitting with Dahlia', 'Etta')]}
    src = {'m1': {'subject': 'Re: Upcoming babysitting dates',
                  'body': 'Dahlia to babysit the girls from 1pm to 6pm.'}}
    n = apply_collective_kids_expansion(pd, KARYN_KIDS, source_lookup=src)
    assert n == 1
    assert pd['events'][0]['child_name'] == 'Etta,Hazel'  # roster order


def test_the_kids_expands_unknown_tag():
    # An Unknown/blank tag with a collective phrase also expands.
    pd = {'events': [_ev('Pizza night', 'Unknown')]}
    src = {'m1': {'subject': 'Dinner',
                  'body': 'The kids will have pizza at 6.'}}
    n = apply_collective_kids_expansion(pd, KARYN_KIDS, source_lookup=src)
    assert n == 1
    assert pd['events'][0]['child_name'] == 'Etta,Hazel'


def test_named_specific_kid_no_collective_not_expanded():
    # 'pick up Etta and the baby' NAMES a specific kid and 'the baby' is NOT a
    # collective-all phrase -> not expanded.
    pd = {'events': [_ev('Pickup', 'Etta')]}
    src = {'m1': {'subject': 'Pickup', 'body': 'Please pick up Etta and the baby at 3.'}}
    n = apply_collective_kids_expansion(pd, KARYN_KIDS, source_lookup=src)
    assert n == 0
    assert pd['events'][0]['child_name'] == 'Etta'


def test_single_kid_household_no_op():
    pd = {'events': [_ev('Babysitting with Dahlia', 'Etta')]}
    src = {'m1': {'subject': 'x', 'body': 'Dahlia to babysit the girls.'}}
    n = apply_collective_kids_expansion(pd, [{'name': 'Etta'}], source_lookup=src)
    assert n == 0
    assert pd['events'][0]['child_name'] == 'Etta'


def test_family_tag_left_alone():
    # A deliberate Family/Both group label is not our case (not a one-kid tag).
    pd = {'events': [_ev('Babysitting with Dahlia', 'Family')]}
    src = {'m1': {'subject': 'x', 'body': 'Dahlia to babysit the girls.'}}
    n = apply_collective_kids_expansion(pd, KARYN_KIDS, source_lookup=src)
    assert n == 0
    assert pd['events'][0]['child_name'] == 'Family'


def test_already_full_roster_no_double_write():
    pd = {'events': [_ev('Babysitting with Dahlia', 'Etta,Hazel')]}
    src = {'m1': {'subject': 'x', 'body': 'Dahlia to babysit the girls.'}}
    n = apply_collective_kids_expansion(pd, KARYN_KIDS, source_lookup=src)
    assert n == 0  # 2+ kids already -> out of scope


def test_no_collective_phrase_no_op():
    pd = {'events': [_ev('Hazel swim lesson', 'Hazel')]}
    src = {'m1': {'subject': 'Swim', 'body': 'Hazel has swim at 3.'}}
    n = apply_collective_kids_expansion(pd, KARYN_KIDS, source_lookup=src)
    assert n == 0
    assert pd['events'][0]['child_name'] == 'Hazel'


def test_gendered_phrase_conservative_in_three_kid_household():
    # 'the girls' in a 3-kid household is NOT expanded (could exclude a boy).
    # Only genderless 'the kids/all' expands in 3+-kid households.
    three = [{'name': 'Etta'}, {'name': 'Hazel'}, {'name': 'Max'}]
    assert _collective_phrase_present('babysit the girls', 3) is False
    assert _collective_phrase_present('babysit all the kids', 3) is True

    pd = {'events': [_ev('Babysitting', 'Etta')]}
    src = {'m1': {'subject': 'x', 'body': 'Dahlia to babysit the girls.'}}
    n = apply_collective_kids_expansion(pd, three, source_lookup=src)
    assert n == 0  # gendered phrase, 3-kid household -> conservative no-op

    pd2 = {'events': [_ev('Babysitting', 'Etta')]}
    src2 = {'m1': {'subject': 'x', 'body': 'Dahlia to babysit all the kids.'}}
    n2 = apply_collective_kids_expansion(pd2, three, source_lookup=src2)
    assert n2 == 1
    assert pd2['events'][0]['child_name'] == 'Etta,Hazel,Max'


def test_fail_open_bad_input():
    assert apply_collective_kids_expansion({'events': [None]}, KARYN_KIDS, {}) == 0
    assert apply_collective_kids_expansion({}, KARYN_KIDS, {}) == 0


# ---- Flag gating in the parser (off = pass never runs) ----------------------

def test_flag_off_by_default():
    from claude_parser import _collective_kids_expansion_enabled
    import os
    os.environ.pop('COLLECTIVE_KIDS_EXPANSION', None)
    assert _collective_kids_expansion_enabled() is False


def test_flag_on_when_set(monkeypatch):
    from claude_parser import _collective_kids_expansion_enabled
    monkeypatch.setenv('COLLECTIVE_KIDS_EXPANSION', '1')
    assert _collective_kids_expansion_enabled() is True
