"""PILL_EVIDENCE_BAR — evidence stamping (attribution_rules.stamp_attribution_evidence).

Founder policy (2026-07-08): a pill is a claim requiring evidence. After all
attribution passes settle, each item is stamped with WHY it's attributed to its
kid: named_in_source / single_kid_household / enrolled_program / user_binding /
inferred. The render bar demotes 'inferred' to pill-less; the rest keep the pill.

These tests cover the classifier for each evidence class (incl. the camp-wide
fanout multi-kid case), plus the top-level stamping pass — stamp point, the
Family/Unknown skip, and fail-open behavior.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from attribution_rules import (
    stamp_attribution_evidence, classify_attribution_evidence,
    _registered_first_names,
    EVIDENCE_NAMED_IN_SOURCE, EVIDENCE_SINGLE_KID, EVIDENCE_ENROLLED_PROGRAM,
    EVIDENCE_USER_BINDING, EVIDENCE_INFERRED,
)

# Two-kid household so single_kid never trivially wins in the multi-kid cases.
TWO_KIDS = [
    {'name': 'Jack', 'camp': 'Camp Ramapo', 'school': 'Fieldston Lower'},
    {'name': 'Lucie', 'camp': 'Camp Ramapo', 'school': 'Riverdale Country'},
]
ONE_KID = [{'name': 'Charles', 'camp': 'Ramaquois', 'school': 'Dalton'}]

RAMAPO_SENDER = 'Camp Ramapo <info@campramapo.org>'


def _classify(item, children, source_lookup=None, user_bindings=None):
    first_names = _registered_first_names(children)
    single = len(first_names) == 1
    return classify_attribution_evidence(
        item, first_names, children, source_lookup or {},
        user_bindings or {}, single)


# ----------------------------- named_in_source -----------------------------

def test_named_in_source_when_kid_first_name_in_body():
    item = {'title': 'Swim group', 'child': 'Jack',
            'source_sender': RAMAPO_SENDER, 'gmail_id': 'm1'}
    src = {'m1': {'subject': 'Update', 'body': "Jack's swim group moves to 10am"}}
    assert _classify(item, TWO_KIDS, source_lookup=src) == EVIDENCE_NAMED_IN_SOURCE


def test_not_named_in_source_when_absent_falls_lower():
    # Kid absent from source, but the sender is Jack's enrolled camp -> program.
    item = {'title': 'Water Day', 'child': 'Jack',
            'source_sender': RAMAPO_SENDER, 'gmail_id': 'm2'}
    src = {'m2': {'subject': 'Water Day', 'body': 'Whole camp water day Friday'}}
    assert _classify(item, TWO_KIDS, source_lookup=src) == EVIDENCE_ENROLLED_PROGRAM


# --------------------------- single_kid_household --------------------------

def test_single_kid_household():
    item = {'title': 'Field trip', 'child': 'Charles',
            'source_sender': 'PTA <pta@random.org>', 'gmail_id': 'm3'}
    # No name in source, sender is not Charles's camp/school -> single-kid wins.
    src = {'m3': {'subject': 'Field trip', 'body': 'Permission slip due Friday'}}
    assert _classify(item, ONE_KID, source_lookup=src) == EVIDENCE_SINGLE_KID


# ---------------------------- enrolled_program -----------------------------

def test_enrolled_program_by_camp_sender():
    item = {'title': 'Color War', 'child': 'Jack',
            'source_sender': RAMAPO_SENDER, 'gmail_id': 'm4'}
    src = {'m4': {'subject': 'Color War', 'body': 'Color war is next week'}}
    assert _classify(item, TWO_KIDS, source_lookup=src) == EVIDENCE_ENROLLED_PROGRAM


def test_enrolled_program_by_school_name():
    item = {'title': 'Half day', 'child': 'Lucie',
            'source_sender': 'Office <office@riverdale.edu>', 'gmail_id': 'm5'}
    src = {'m5': {'subject': 'Riverdale Country half day',
                  'body': 'Riverdale Country School has a half day Monday'}}
    assert _classify(item, TWO_KIDS, source_lookup=src) == EVIDENCE_ENROLLED_PROGRAM


def test_enrolled_program_multi_kid_fanout_shared_camp():
    # The camp-wide fanout mints 'Jack,Lucie' — both attend Camp Ramapo, and the
    # source names neither. Must stamp enrolled_program so the multi-pill survives.
    item = {'title': 'Camp Closed', 'child': 'Jack,Lucie',
            'source_sender': RAMAPO_SENDER, 'gmail_id': 'm6'}
    src = {'m6': {'subject': 'Camp Closed', 'body': 'Camp Ramapo closed Monday'}}
    assert _classify(item, TWO_KIDS, source_lookup=src) == EVIDENCE_ENROLLED_PROGRAM


# ------------------------------ user_binding -------------------------------

def test_user_binding_when_corrected_domain_matches():
    item = {'title': 'Registration open', 'child': 'Jack',
            'source_sender': 'Ballet <news@balletschool.com>', 'gmail_id': 'm7'}
    src = {'m7': {'subject': 'Registration', 'body': 'Fall registration is open'}}
    bindings = {'balletschool.com': {'Jack'}}
    assert _classify(item, TWO_KIDS, source_lookup=src,
                     user_bindings=bindings) == EVIDENCE_USER_BINDING


def test_user_binding_subdomain_suffix_match():
    item = {'title': 'Recital', 'child': 'Lucie',
            'source_sender': 'Dance <hi@mg.dancestudio.com>', 'gmail_id': 'm8'}
    src = {'m8': {'subject': 'Recital', 'body': 'Spring recital details'}}
    bindings = {'dancestudio.com': {'Lucie'}}
    assert _classify(item, TWO_KIDS, source_lookup=src,
                     user_bindings=bindings) == EVIDENCE_USER_BINDING


# -------------------------------- inferred ---------------------------------

def test_inferred_when_no_evidence():
    # Two-kid household, kid absent from source, sender is neither camp/school
    # nor a corrected binding -> a pure guess.
    item = {'title': 'Book fair', 'child': 'Jack',
            'source_sender': 'News <news@somewhere.org>', 'gmail_id': 'm9'}
    src = {'m9': {'subject': 'Book fair', 'body': 'The book fair is next week'}}
    assert _classify(item, TWO_KIDS, source_lookup=src) == EVIDENCE_INFERRED


def test_auto_binding_does_not_count_as_evidence():
    # user_bindings is the correction-only map; an item whose only support would
    # be an auto binding is passed an EMPTY map here -> still inferred.
    item = {'title': 'Newsletter', 'child': 'Jack',
            'source_sender': 'News <n@auto-inferred.org>', 'gmail_id': 'm10'}
    src = {'m10': {'subject': 'Newsletter', 'body': 'This week at school'}}
    assert _classify(item, TWO_KIDS, source_lookup=src,
                     user_bindings={}) == EVIDENCE_INFERRED


# --------------------------- Family/Unknown skip ---------------------------

def test_family_and_unknown_return_none():
    for kid in ('Family', 'Unknown', 'both', '', None):
        item = {'title': 'All-school picnic', 'child': kid,
                'source_sender': RAMAPO_SENDER}
        assert _classify(item, TWO_KIDS) is None


# --------------------------- top-level stamping ----------------------------

def test_stamp_writes_attribution_evidence_key():
    parsed = {
        'events': [
            {'title': 'Swim', 'child': 'Jack', 'source_sender': RAMAPO_SENDER,
             'gmail_id': 'a'},
        ],
        'action_items': [
            {'task': 'Register', 'child': 'Family', 'source_sender': RAMAPO_SENDER},
        ],
    }
    src = {'a': {'subject': 'Swim', 'body': "Jack's swim group"}}
    tally = stamp_attribution_evidence(parsed, TWO_KIDS, source_lookup=src)
    assert parsed['events'][0]['_attribution_evidence'] == EVIDENCE_NAMED_IN_SOURCE
    # Family item is skipped (no key written).
    assert '_attribution_evidence' not in parsed['action_items'][0]
    assert tally.get(EVIDENCE_NAMED_IN_SOURCE) == 1


def test_stamp_covers_hidden_sidecars():
    parsed = {
        '_hidden_events': [
            {'title': 'Water Day', 'child': 'Jack', 'source_sender': RAMAPO_SENDER,
             'gmail_id': 'h'},
        ],
    }
    src = {'h': {'subject': 'Water Day', 'body': 'Camp Ramapo water day'}}
    stamp_attribution_evidence(parsed, TWO_KIDS, source_lookup=src)
    assert parsed['_hidden_events'][0]['_attribution_evidence'] == \
        EVIDENCE_ENROLLED_PROGRAM


def test_stamp_fail_open_on_bad_input():
    # Must never raise into the pipeline.
    assert stamp_attribution_evidence(None, TWO_KIDS) == {}
    assert stamp_attribution_evidence({'events': [None, 'x']}, TWO_KIDS) == {}


def test_stamp_no_children_is_noop():
    parsed = {'events': [{'title': 'x', 'child': 'Jack'}]}
    assert stamp_attribution_evidence(parsed, []) == {}
    assert '_attribution_evidence' not in parsed['events'][0]
