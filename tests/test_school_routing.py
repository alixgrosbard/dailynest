"""S4 — route a school-named item to the right kid, not all kids.

Real customer issue (founder spot-check, 2026-06-07): an item about "Fieldston
Middle" was tagged to ALL kids when it belongs to Eddie (the middle-schooler).
Mirrors the camp-routing pass: when an item names a kid's school distinctively,
route it to that kid — but ONLY when unambiguous. Siblings at the same school in
different divisions (Fieldston Lower vs Middle) disambiguate on the division
token; if it can't be resolved, leave it Family (never guess a kid).

Safety contract (same as apply_camp_routing):
  - only overrides Family / Unknown / '' — never clobbers a correct kid.
  - multiple distinct matches -> name them all (comma), not silent single-pick.
  - no confident match -> unchanged.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from attribution_rules import (
    match_school_kid, apply_school_routing, is_all_school_title)


KIDS_FIELDSTON_SIBLINGS = [
    {'name': 'Eddie', 'school': 'Fieldston Middle School'},
    {'name': 'Mia', 'school': 'Fieldston Lower School'},
]
KIDS_SINGLE = [{'name': 'Eddie', 'school': 'Fieldston Middle School'}]
KIDS_SAME_SCHOOL = [
    {'name': 'Anna', 'school': 'Brearley School'},
    {'name': 'Beth', 'school': 'Brearley School'},
]


def test_single_kid_school_match_routes_to_that_kid():
    assert match_school_kid(KIDS_SINGLE, subject='Fieldston Middle School Update',
                            body='spring concert details') == 'Eddie'


def test_division_token_disambiguates_siblings():
    """'Fieldston Middle' must route to Eddie, NOT Mia (Fieldston Lower)."""
    assert match_school_kid(KIDS_FIELDSTON_SIBLINGS,
                            subject='Fieldston Middle School drama club') == 'Eddie'
    assert match_school_kid(KIDS_FIELDSTON_SIBLINGS,
                            body='A note from Fieldston Lower School') == 'Mia'


def test_school_name_without_division_stays_family():
    """Just 'Fieldston' with siblings in different divisions can't be resolved
    -> no kid (leave Family). Never guess."""
    assert match_school_kid(KIDS_FIELDSTON_SIBLINGS,
                            subject='Fieldston news', body='general update') is None


def test_two_kids_same_school_names_both():
    out = match_school_kid(KIDS_SAME_SCHOOL, subject='Brearley spring concert')
    assert out == 'Anna,Beth'


def test_no_school_mention_returns_none():
    assert match_school_kid(KIDS_SINGLE, subject='dentist appointment',
                            body='cleaning at 3pm') is None


def test_generic_short_token_does_not_false_match():
    kids = [{'name': 'Sam', 'school': 'PS 6'}]
    # an email that merely says "please send 6 forms" must not route to Sam
    assert match_school_kid(kids, body='please send 6 forms') is None


def test_apply_school_routing_only_overrides_family():
    items = [
        {'title': 'Fieldston Middle School play', 'child_name': 'Family'},
        {'title': 'Fieldston Middle School play', 'child_name': 'Lucie'},  # already a kid
    ]
    n = apply_school_routing(items, KIDS_SINGLE)
    assert n == 1
    assert items[0]['child_name'] == 'Eddie'      # Family -> routed
    assert items[1]['child_name'] == 'Lucie'      # specific kid -> untouched


def test_apply_school_routing_handles_action_and_event_fields():
    """events use child_name; schedule_changes use child. Both route."""
    events = [{'title': 'Fieldston Middle School concert', 'child_name': ''}]
    sched = [{'change': 'Fieldston Middle School early dismissal', 'child': 'Unknown'}]
    apply_school_routing(events, KIDS_SINGLE)
    apply_school_routing(sched, KIDS_SINGLE)
    assert events[0]['child_name'] == 'Eddie'
    assert sched[0]['child'] == 'Eddie'


def test_routing_source_stamped():
    items = [{'title': 'Fieldston Middle School fair', 'child_name': 'Family'}]
    apply_school_routing(items, KIDS_SINGLE)
    assert items[0].get('_routing_source') == 'school_kid'


def test_long_school_name_partial_mention_is_safe_miss():
    """Kid stored as 'Ethical Culture Fieldston School' but the email only says
    'Fieldston' -> ALL-tokens rule means no match (safe), not a guess."""
    kids = [{'name': 'Eddie', 'school': 'Ethical Culture Fieldston School'}]
    assert match_school_kid(kids, subject='Fieldston news', body='update') is None


def test_overlapping_shared_token_does_not_false_match():
    """Two schools sharing one token ('Central') but the email names only the
    shared token -> neither matches (each needs its own distinctive token)."""
    kids = [{'name': 'Jane', 'school': 'Central Park School'},
            {'name': 'Jack', 'school': 'Central Synagogue'}]
    assert match_school_kid(kids, subject='Central news', body='general') is None


def test_all_school_title_stays_family_even_with_school_named():
    """A school-WIDE title (P+T conferences) must NOT be claimed for one kid,
    even though it names the school — that's the all-school rule's job."""
    title = 'Fieldston Middle School P+T Conferences'
    assert is_all_school_title(title)  # precondition: recognized as all-school
    items = [{'title': title, 'child_name': 'Family'}]
    n = apply_school_routing(items, KIDS_SINGLE)
    assert n == 0
    assert items[0]['child_name'] == 'Family'
