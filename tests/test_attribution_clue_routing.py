"""Area 4 (2026-06-04): structural-clue routing — teacher-signature (promote-
only) + grade-proximity (re-route among real kids only). NO compact '3Y' codes
(verified false-positive-prone), NO Family demotion. The method is called
directly here; in production it's gated OFF by ATTRIBUTION_CLUE_ROUTING.
"""
import sys
import os as _os
sys.path.insert(0, _os.path.join(_os.path.dirname(__file__), '..'))

from grade_utils import resolve_grade_to_single_kid


def make_parser(known_children):
    from claude_parser import ClaudeParser
    return ClaudeParser(user_name='Alix Anfang', known_children=known_children)


# ---- resolver unit ----

def test_resolver_single_match():
    assert resolve_grade_to_single_kid('3rd grade', {'Ben': '3', 'Mae': '1'}) == 'Ben'


def test_resolver_no_match_returns_empty():
    assert resolve_grade_to_single_kid('5th grade', {'Ben': '3', 'Mae': '1'}) == ''


def test_resolver_ambiguous_returns_none():
    assert resolve_grade_to_single_kid('3rd grade', {'A': '3', 'B': '3'}) is None


# ---- teacher-signature promote-only ----

def _kids_teacher():
    return [{'name': 'Jack', 'class_identifier': 'Mrs. Lee', 'grade': 1},
            {'name': 'Ben', 'class_identifier': 'Mr. Diaz', 'grade': 3}]


def test_teacher_signature_promotes_family_item():
    p = make_parser(_kids_teacher())
    res = {'events': [{'child': 'Family', 'title': 'Class news',
                       'description': 'Have a great week. Warmly, Mrs. Lee'}]}
    p._enforce_structural_clue_routing(res)
    assert res['events'][0]['child'] == 'Jack'
    assert res['events'][0]['_routing_source'] == 'teacher_signature'


def test_teacher_does_not_override_specific_kid():
    p = make_parser(_kids_teacher())
    res = {'events': [{'child': 'Ben', 'title': 'Class news',
                       'description': 'Warmly, Mrs. Lee'}]}
    p._enforce_structural_clue_routing(res)
    assert res['events'][0]['child'] == 'Ben'  # promote-only: not overridden


def test_two_kids_same_teacher_left_as_family():
    p = make_parser([{'name': 'Jack', 'class_identifier': 'Mrs. Lee', 'grade': 1},
                     {'name': 'Mae', 'class_identifier': 'Mrs. Lee', 'grade': 2}])
    res = {'events': [{'child': 'Family', 'title': 'News', 'description': 'Warmly, Mrs. Lee'}]}
    p._enforce_structural_clue_routing(res)
    assert res['events'][0]['child'] == 'Family'  # ambiguous -> no single pick


def test_common_noun_surname_no_false_match():
    p = make_parser([{'name': 'Jack', 'class_identifier': 'Ms. Park', 'grade': 1},
                     {'name': 'Ben', 'class_identifier': 'Mr. Diaz', 'grade': 3}])
    res = {'events': [{'child': 'Family', 'title': 'Class trip to the park',
                       'description': 'Meet at the park entrance'}]}
    p._enforce_structural_clue_routing(res)
    assert res['events'][0]['child'] == 'Family'  # 'park' is blacklisted


# ---- grade-proximity re-route ----

def _kids_grade():
    return [{'name': 'Jack', 'school': 'ECFS', 'grade': 1},
            {'name': 'Ben', 'school': 'ECFS', 'grade': 3}]


def test_grade_proximity_reroutes_wrong_sibling():
    p = make_parser(_kids_grade())
    res = {'events': [{'child': 'Jack', 'title': 'Third Grade Celebration'}]}
    p._enforce_structural_clue_routing(res)
    assert res['events'][0]['child'] == 'Ben'
    assert res['events'][0]['_routing_source'] == 'grade_proximity'


def test_grade_proximity_no_family_demote_on_no_match():
    p = make_parser(_kids_grade())
    res = {'events': [{'child': 'Jack', 'title': '5th Grade Concert'}]}
    p._enforce_structural_clue_routing(res)
    assert res['events'][0]['child'] == 'Jack'  # never demoted to Family here


def test_grade_proximity_leaves_literal_name_in_title():
    # A literal kid name in the title outranks a grade label.
    p = make_parser(_kids_grade())
    res = {'events': [{'child': 'Jack', 'title': "Jack joins the 3rd Grade Field Trip"}]}
    p._enforce_structural_clue_routing(res)
    assert res['events'][0]['child'] == 'Jack'


def test_grade_proximity_ambiguous_left_alone():
    p = make_parser([{'name': 'Mae', 'grade': 3}, {'name': 'Ada', 'grade': 3}])
    res = {'events': [{'child': 'Mae', 'title': 'Third Grade Party'}]}
    p._enforce_structural_clue_routing(res)
    assert res['events'][0]['child'] == 'Mae'


def test_compact_code_not_parsed_no_false_positive():
    # Verified false-positive titles must NOT trigger any re-route.
    p = make_parser(_kids_grade())
    for title in ('Spring 5K Fun Run', '3D Movie Night', 'Room 3B Cleanup',
                  'Section 4C Picnic', 'Bus 12B route change'):
        res = {'events': [{'child': 'Jack', 'title': title}]}
        p._enforce_structural_clue_routing(res)
        assert res['events'][0]['child'] == 'Jack', title


def test_current_grade_text_column_also_works():
    p = make_parser([{'name': 'Jack', 'current_grade': '1st', 'grade': None},
                     {'name': 'Ben', 'current_grade': '3rd', 'grade': None}])
    res = {'events': [{'child': 'Jack', 'title': 'Third Grade Celebration'}]}
    p._enforce_structural_clue_routing(res)
    assert res['events'][0]['child'] == 'Ben'
