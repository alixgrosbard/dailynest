"""SHARED_PROGRAM_CONTEXT's fan-out survives the post-extraction enforcers.

Found 2026-08-10 via the real-model bench (shared_camp_all_campers_control):
the model correctly answered 'Maya,Leo' for an all-campers email, but two
post-extraction enforcers (_enforce_school_routing, _enforce_activity_routing)
each recognize "already correctly attributed" by testing whether the child
value is an EXACT match against a single registered kid's name. A comma-
joined multi-kid value can never pass that test, so both enforcers mistook
the model's correct fan-out for an invented/unrecognized label, re-derived
attribution from scratch, and — when BOTH kids' tokens matched (exactly the
shared-activity case) — threw the specific answer away for a generic
Family/Unknown. Bench evidence: raw model output 'Maya,Leo', final rendered
value 'Family' (event) / 'Unknown' (action).

attribution_rules.value_is_fully_registered_kids closes this: a comma-joined
value where every member is a registered kid now reads as "already
attributed", exactly like a single exact-name match always did.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import attribution_rules as ar
from claude_parser import ClaudeParser


REGISTERED = {'maya', 'leo'}


# ---------------------------------------------------------------------------
# The shared predicate, in isolation
# ---------------------------------------------------------------------------

def test_single_registered_name_is_recognized():
    assert ar.value_is_fully_registered_kids('Maya', REGISTERED) is True


def test_single_registered_name_case_insensitive():
    assert ar.value_is_fully_registered_kids('MAYA', REGISTERED) is True


def test_comma_joined_all_registered_is_recognized():
    assert ar.value_is_fully_registered_kids('Maya,Leo', REGISTERED) is True


def test_comma_joined_with_whitespace_is_recognized():
    assert ar.value_is_fully_registered_kids('Maya, Leo', REGISTERED) is True


def test_partially_unregistered_is_not_recognized():
    # One real kid, one invented/classmate name — must NOT pass, this is
    # exactly the shape an invented-label bug would slip through as.
    assert ar.value_is_fully_registered_kids('Maya,Oak Room', REGISTERED) is False


def test_wholly_invented_label_is_not_recognized():
    assert ar.value_is_fully_registered_kids('Oak Room', REGISTERED) is False


def test_generic_values_are_not_recognized():
    for v in ('Family', 'Unknown', 'Both', '', None):
        assert ar.value_is_fully_registered_kids(v, REGISTERED) is False


def test_trailing_commas_and_blanks_ignored():
    assert ar.value_is_fully_registered_kids('Maya,Leo,', REGISTERED) is True
    assert ar.value_is_fully_registered_kids('Maya,,Leo', REGISTERED) is True


# ---------------------------------------------------------------------------
# _enforce_activity_routing: the confirmed live defect site
# ---------------------------------------------------------------------------

def _parser_with_kids(kids):
    p = ClaudeParser.__new__(ClaudeParser)
    p.known_children = kids
    p.user_id = None
    p.db = None
    return p


def test_activity_routing_preserves_multi_kid_fanout():
    kids = [
        {'name': 'Maya', 'activities': ['Camp Birchwood']},
        {'name': 'Leo', 'activities': ['Camp Birchwood']},
    ]
    p = _parser_with_kids(kids)
    items = [{'child': 'Maya,Leo', 'title': 'Visiting Day - Camp Birchwood'}]
    out = p._enforce_activity_routing(items)
    assert out[0]['child'] == 'Maya,Leo'


def test_activity_routing_still_derives_from_scratch_for_single_kid():
    # Regression: the fix must not break the existing single-match path.
    kids = [
        {'name': 'Maya', 'activities': ['Ballet']},
        {'name': 'Leo', 'activities': ['Soccer']},
    ]
    p = _parser_with_kids(kids)
    items = [{'child': 'Family', 'title': 'Ballet recital'}]
    out = p._enforce_activity_routing(items)
    assert out[0]['child'] == 'Maya'


def test_activity_routing_still_falls_back_to_family_for_ambiguous_single_names():
    # Regression: an UNATTRIBUTED item matching two kids' activities still
    # correctly falls back to Family — only an ALREADY-comma-attributed
    # value is protected now.
    kids = [
        {'name': 'Maya', 'activities': ['Camp Birchwood']},
        {'name': 'Leo', 'activities': ['Camp Birchwood']},
    ]
    p = _parser_with_kids(kids)
    items = [{'child': 'Unknown', 'title': 'Camp Birchwood medication form'}]
    out = p._enforce_activity_routing(items)
    assert out[0]['child'] == 'Family'


def test_activity_routing_still_rejects_invented_labels():
    # Regression: a genuinely invented/unrecognized single label (not a
    # registered kid, not a comma-joined registered set) still goes
    # through the existing re-derivation path unchanged.
    kids = [{'name': 'Maya', 'activities': ['Camp Birchwood']}]
    p = _parser_with_kids(kids)
    items = [{'child': 'Oak Room', 'title': 'Camp Birchwood medication form'}]
    out = p._enforce_activity_routing(items)
    assert out[0]['child'] == 'Maya'


# ---------------------------------------------------------------------------
# _enforce_school_routing: the latent (not exercised by the bench email, but
# real) defect site — a shared-school family whose email DOES mention the
# school.
# ---------------------------------------------------------------------------

def test_school_routing_preserves_multi_kid_fanout_when_school_matches():
    kids = [
        {'name': 'Maya', 'school': 'PS 41'},
        {'name': 'Leo', 'school': 'PS 41'},
    ]
    p = _parser_with_kids(kids)
    items = [{'child': 'Maya,Leo', 'title': 'PS 41 Family Picnic',
              'source_subject': 'PS 41 Family Picnic'}]
    out = p._enforce_school_routing(items)
    assert out[0]['child'] == 'Maya,Leo'


def test_school_routing_still_reattributes_invented_classroom_labels():
    # Regression: the classic case this function exists for — a stray
    # classroom name gets rebound to the one kid whose school matches.
    kids = [{'name': 'Maya', 'school': 'PS 41'}]
    p = _parser_with_kids(kids)
    items = [{'child': 'Oak Room', 'title': 'PS 41 field trip',
              'source_subject': 'PS 41 field trip'}]
    out = p._enforce_school_routing(items)
    assert out[0]['child'] == 'Maya'


def test_normalize_child_preserves_multi_kid_fanout():
    # THIRD site found via the real-model bench, after fixing the two
    # enforcers above: _normalize_child_to_registered_kid's ^name\b
    # last-name-suffix collapse treats a comma as a word boundary, so
    # 'Maya,Leo' matches ONLY the 'Maya' pattern and silently drops Leo.
    kids = [{'name': 'Maya'}, {'name': 'Leo'}]
    p = _parser_with_kids(kids)
    items = [{'child': 'Maya,Leo', 'title': 'Visiting Day'}]
    out = p._normalize_child_to_registered_kid(items)
    assert out[0]['child'] == 'Maya,Leo'


def test_normalize_child_still_collapses_last_name_suffix():
    # Regression: the function's actual purpose — 'Hayes Pennington' ->
    # 'Hayes' when only the first name is registered — must still work.
    kids = [{'name': 'Hayes'}]
    p = _parser_with_kids(kids)
    items = [{'child': 'Hayes Pennington', 'title': 'OT session'}]
    out = p._normalize_child_to_registered_kid(items)
    assert out[0]['child'] == 'Hayes'


def test_school_routing_still_demotes_wrong_school_single_kid():
    # Regression: a kid attributed to the WRONG school still gets demoted
    # to Family — this fix only protects an already-correct multi-kid
    # fan-out, not a wrong single-kid attribution.
    kids = [{'name': 'Chloe', 'school': 'Brearley'}]
    p = _parser_with_kids(kids)
    items = [{'child': 'Chloe', 'title': 'Brownstone School Art Show',
              'source_subject': 'Brownstone School Art Show'}]
    out = p._enforce_school_routing(items)
    assert out[0]['child'] == 'Family'
