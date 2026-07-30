"""FIX 1 — title/body kid-mismatch resolver (attribution_rules).

The Charles/Luca case: an item tagged registered kid X whose description
prominently names a DIFFERENT single registered kid Y in possessive/"for Y"
form. DESCRIPTION-STRIP ONLY since the 2026-07-30 consolidation ruling: the
former branch (a) (title also frames Y -> reattribute) was RETIRED — that
shape is apply_title_kid_override's jurisdiction now (the one override
path; its ported anchors live in tests/test_title_kid_override.py). Here:
title names X or no kid -> keep X, strip the conflicting sentence; title
frames Y -> NO-OP (hands off to the override pass). No-op when names agree
or the description names 2+ kids.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from attribution_rules import resolve_title_body_kid_mismatch

CHILDREN = [
    {'name': 'Charles'},
    {'name': 'Luca'},
    {'name': 'Mia'},
]


def _event(child, title, description):
    return {'child': child, 'child_name': child, 'title': title,
            'description': description}


class TestTitleFramedShapeIsHandsOff:
    """Branch (a) RETIRED: when the TITLE frames Y, this pass must do
    NOTHING — no reattribution (that moved to apply_title_kid_override) and
    no description strip (that would erase the true subject's evidence).
    The same inputs' override outcomes are pinned in
    tests/test_title_kid_override.py (ported)."""

    def test_title_names_y_is_a_noop(self):
        pd = {'events': [_event(
            'Charles',
            "Complete Luca's enrollment form",
            "Complete Luca's enrollment form before the first day.")]}
        before = dict(pd['events'][0])
        n = resolve_title_body_kid_mismatch(pd, CHILDREN)
        assert n == 0
        assert pd['events'][0] == before

    def test_title_for_y_is_a_noop(self):
        pd = {'action_items': [{
            'child': 'Charles', 'child_name': 'Charles',
            'task': "Sign the permission slip for Luca",
            'description': "Sign the permission slip for Luca by Friday."}]}
        before = dict(pd['action_items'][0])
        n = resolve_title_body_kid_mismatch(pd, CHILDREN)
        assert n == 0
        assert pd['action_items'][0] == before


class TestBranchBStrip:
    def test_title_names_x_keeps_x_strips_sentence(self):
        # Title is about Charles (for Charles); description's conflicting
        # sentence is possessive-about Luca. Only Luca is possessive in the
        # DESCRIPTION, so it's an unambiguous single-Y conflict.
        pd = {'events': [_event(
            'Charles',
            "Soccer signup for Charles",
            "Soccer signup is due Friday. "
            "Complete Luca's enrollment form too.")]}
        n = resolve_title_body_kid_mismatch(pd, CHILDREN)
        assert n == 1
        ev = pd['events'][0]
        assert ev['child'] == 'Charles'  # kept
        assert "Luca" not in ev['description']
        assert "Soccer signup is due Friday." in ev['description']
        assert ev.get('_desc_mismatch_stripped') is True

    def test_no_kid_in_title_keeps_x_strips_sentence(self):
        pd = {'events': [_event(
            'Charles',
            "Enrollment paperwork",
            "Enrollment paperwork is due soon. "
            "Complete Luca's medical form.")]}
        n = resolve_title_body_kid_mismatch(pd, CHILDREN)
        assert n == 1
        ev = pd['events'][0]
        assert ev['child'] == 'Charles'
        assert "Luca" not in ev['description']
        assert "Enrollment paperwork is due soon." in ev['description']


class TestNoOps:
    def test_names_agree_no_change(self):
        pd = {'events': [_event(
            'Luca', "Luca's form", "Complete Luca's enrollment form.")]}
        before = dict(pd['events'][0])
        n = resolve_title_body_kid_mismatch(pd, CHILDREN)
        assert n == 0
        assert pd['events'][0] == before

    def test_two_kids_in_description_left_alone(self):
        # Ambiguous: description names both Luca and Mia possessively.
        pd = {'events': [_event(
            'Charles',
            "Sibling forms",
            "Complete Luca's form and Mia's form.")]}
        before_desc = pd['events'][0]['description']
        n = resolve_title_body_kid_mismatch(pd, CHILDREN)
        assert n == 0
        assert pd['events'][0]['child'] == 'Charles'
        assert pd['events'][0]['description'] == before_desc

    def test_comma_multi_current_tag_unaffected(self):
        # child is a comma-multi (not a single registered kid) -> not judged.
        pd = {'events': [_event(
            'Charles,Mia',
            "Combined event",
            "Complete Luca's form.")]}
        n = resolve_title_body_kid_mismatch(pd, CHILDREN)
        assert n == 0
        assert pd['events'][0]['child'] == 'Charles,Mia'

    def test_incidental_mention_not_possessive_left_alone(self):
        # Luca is named but NOT in possessive/"for" form -> not a conflict.
        pd = {'events': [_event(
            'Charles',
            "Charles pickup",
            "Charles pickup at 3pm. Luca and friends will wave goodbye.")]}
        before_desc = pd['events'][0]['description']
        n = resolve_title_body_kid_mismatch(pd, CHILDREN)
        assert n == 0
        assert pd['events'][0]['description'] == before_desc

    def test_family_tag_not_judged(self):
        pd = {'events': [_event(
            'Family', "School news", "Complete Luca's form.")]}
        n = resolve_title_body_kid_mismatch(pd, CHILDREN)
        assert n == 0

    def test_no_children_fail_open(self):
        pd = {'events': [_event('Charles', "t", "Complete Luca's form.")]}
        assert resolve_title_body_kid_mismatch(pd, []) == 0

    def test_empty_parsed_data_safe(self):
        assert resolve_title_body_kid_mismatch({}, CHILDREN) == 0
