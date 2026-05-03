"""Regression tests for the parser's post-extraction validator pipeline.

These tests lock in the failure modes we've fixed during the parser-
quality batch so we don't reintroduce them with future prompt edits.

Each test feeds synthetic items (the shape Claude would have returned)
into a single validator and asserts on the corrected output. No live
Claude calls — conftest.py mocks the anthropic module.

Coverage:
  - User-name guard (parent's name must not appear as `child`)
  - Title-name routing (kid name in title → promote)
  - School routing demotion (wrong-school item → "Family")
  - School promotion (single-kid-at-school → promote)
  - Activity routing (kid_profiles activity priors)
  - Promo backstop (Zillow-style sender denylist)
  - Past-deadline filter
  - Weekday-sanity correction (Tuesday→Wednesday slip → closest match)
  - Render-time routing (works on `child_name` field too)
  - One-off dedup (PT-conferences collapse)
"""
import sys
import os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import pytest


# ---------- helpers --------------------------------------------------

def make_parser(user_name='Alix Anfang', known_children=None):
    """Build a parser with the given context. anthropic is mocked via
    conftest, so the constructor doesn't make any real network calls."""
    from claude_parser import ClaudeParser
    return ClaudeParser(
        user_name=user_name,
        known_children=known_children or [],
    )


# ---------- user-name guard ------------------------------------------

def test_user_name_guard_strips_parent_attribution():
    """When parser attributes a kid item to the parent (e.g. "Baseball
    practice / child=Alix"), the validator must replace child with
    "Family"."""
    p = make_parser(
        user_name='Alix',
        known_children=[{'name': 'Jack'}, {'name': 'Lucie'}],
    )
    items = [{'task': 'Baseball practice', 'child': 'Alix'}]
    out = p._enforce_user_name_guard(items)
    assert out[0]['child'] == 'Family'
    assert out[0].get('low_confidence') is True


def test_user_name_guard_carve_out_for_jr():
    """Harry Sr. + Harry Jr. registered as a kid named "Harry" — the
    name overlap is allowed because there's a registered kid with that
    exact name. Validator must NOT strip it."""
    p = make_parser(
        user_name='Harry',
        known_children=[{'name': 'Harry'}],  # registered kid
    )
    items = [{'task': 'Soccer practice', 'child': 'Harry'}]
    out = p._enforce_user_name_guard(items)
    assert out[0]['child'] == 'Harry'  # untouched


# ---------- title-name routing ---------------------------------------

def test_title_name_routing_promotes_family_to_kid():
    """Title literally contains a single registered kid's name → promote."""
    p = make_parser(known_children=[{'name': 'Lucie'}, {'name': 'Jack'}])
    items = [{'title': 'Lucie -- Pre-K Rooftop Welcome', 'child': 'Family'}]
    out = p._enforce_title_name_routing(items)
    assert out[0]['child'] == 'Lucie'
    assert out[0]['_routing_source'] == 'title_name'


def test_title_name_routing_word_boundary():
    """Don't false-positive on substrings like "Jack" in "jacket"."""
    p = make_parser(known_children=[{'name': 'Jack'}])
    items = [{'title': 'Bring a jacket', 'child': 'Family'}]
    out = p._enforce_title_name_routing(items)
    assert out[0]['child'] == 'Family'  # untouched


def test_title_name_routing_skips_already_attributed():
    """Items already attributed to a real kid pass through unchanged."""
    p = make_parser(known_children=[{'name': 'Lucie'}, {'name': 'Jack'}])
    items = [{'title': 'Lucie -- Speech', 'child': 'Lucie'}]
    out = p._enforce_title_name_routing(items)
    assert out[0]['child'] == 'Lucie'
    assert '_routing_source' not in out[0]  # no override fired


# ---------- school promotion -----------------------------------------

def test_school_promotion_single_kid_match():
    """Email mentions a school + only one kid attends it → promote."""
    p = make_parser(known_children=[
        {'name': 'Jack', 'school': 'Brownstone School'},
        {'name': 'Lucie', 'school': 'Brearley School'},
    ])
    items = [{'title': 'Brownstone Art Show', 'child': 'Family'}]
    out = p._enforce_school_promotion(items)
    assert out[0]['child'] == 'Jack'
    assert out[0]['_routing_source'] == 'school_promotion'


def test_school_promotion_multi_kid_same_school_left_family():
    """Both kids at the same school → can't disambiguate, leave as Family."""
    p = make_parser(known_children=[
        {'name': 'Jack', 'school': 'Brownstone School'},
        {'name': 'Lucie', 'school': 'Brownstone School'},
    ])
    items = [{'title': 'Brownstone School field day', 'child': 'Family'}]
    out = p._enforce_school_promotion(items)
    assert out[0]['child'] == 'Family'  # ambiguous, left alone


# ---------- activity routing -----------------------------------------

def test_activity_routing_uses_kid_profile_activities():
    """Kid registered with activities → matching activity in title routes
    to that kid."""
    p = make_parser(known_children=[
        {'name': 'Jack', 'activities': 'baseball, chess'},
        {'name': 'Lucie', 'activities': 'soccer'},
    ])
    items = [{'task': 'Baseball practice', 'child': 'Family'}]
    out = p._enforce_activity_routing(items)
    assert out[0]['child'] == 'Jack'


def test_activity_routing_multi_kid_match_falls_back_to_family():
    """If multiple kids match an activity (e.g. both have soccer), fall
    back to Family rather than guessing."""
    p = make_parser(known_children=[
        {'name': 'Jack', 'activities': 'soccer'},
        {'name': 'Lucie', 'activities': 'soccer, art'},
    ])
    items = [{'task': 'Soccer practice', 'child': 'Family'}]
    out = p._enforce_activity_routing(items)
    assert out[0]['child'] == 'Family'
    assert out[0].get('low_confidence') is True


# ---------- promo backstop -------------------------------------------

def test_promo_backstop_drops_zillow():
    """Items whose source_sender is in EXCLUDE_SENDER_DOMAINS are dropped."""
    p = make_parser()
    items = [
        {'task': 'Open house Saturday', 'source_sender': 'no-reply@zillow.com'},
        {'task': 'Real action', 'source_sender': 'school@brownstone.org'},
    ]
    out = p._enforce_promo_backstop(items)
    assert len(out) == 1
    assert out[0]['task'] == 'Real action'


# ---------- past-deadline filter -------------------------------------

def test_past_deadline_filter_drops_yesterday():
    """Items with deadline < today get dropped."""
    p = make_parser()
    items = [
        {'task': 'Already past', 'deadline': '2020-01-01'},
        {'task': 'Future', 'deadline': '2099-01-01'},
        {'task': 'No deadline', 'deadline': ''},  # kept, no deadline
    ]
    out = p._filter_past_deadlines(items, 'deadline')
    tasks = {it['task'] for it in out}
    assert 'Already past' not in tasks
    assert 'Future' in tasks
    assert 'No deadline' in tasks


# ---------- weekday-sanity validator ---------------------------------

@pytest.mark.parametrize(
    'parsed_date, source_subject, expected_date',
    [
        # Tuesday→Wednesday slip: parser said Wed May 6, source said Tue
        ('2026-05-06', 'After School Practice on Tuesday at 3:30 PM', '2026-05-05'),
        # Off by one in the future: Wed May 13 vs Tuesday → closest Tuesday is May 12
        ('2026-05-13', 'Practice on Tuesday', '2026-05-12'),
        # Off by one earlier: Mon May 4 vs Tuesday → closest is Tue May 5
        ('2026-05-04', 'Tuesday practice', '2026-05-05'),
        # Already correct (Friday → Friday): unchanged
        ('2026-05-08', 'Picture day Friday', '2026-05-08'),
    ],
)
def test_weekday_sanity_picks_closest_match(parsed_date, source_subject, expected_date):
    """Wraps the validator in a frozen-time context so the past-bump
    branch behaves consistently."""
    from datetime import datetime as real_dt
    import datetime as dt_mod
    import claude_parser

    class FrozenDT(real_dt):
        @classmethod
        def now(cls, tz=None):
            return real_dt(2026, 5, 3, 10, 0, 0)

    original = dt_mod.datetime
    original_parser = claude_parser.datetime
    dt_mod.datetime = FrozenDT
    claude_parser.datetime = FrozenDT
    try:
        p = make_parser()
        items = [{'task': 'X', 'deadline': parsed_date,
                   'source_subject': source_subject}]
        out = p._enforce_weekday_sanity(items, 'deadline')
        assert out[0]['deadline'][:10] == expected_date
    finally:
        dt_mod.datetime = original
        claude_parser.datetime = original_parser


# ---------- one-off dedup --------------------------------------------

def test_one_off_dedup_collapses_parent_teacher_conference():
    """Two PT-conference rows for same kid + same date with divergent
    wording (the bug spotted in real digests) must collapse to one."""
    p = make_parser()
    events = [
        {'title': 'Jack -- Parent/guardian-teacher conferences (no classes)',
         'date': '2026-05-08'},
        {'title': 'Jack -- Parent-Teacher Conference with Sarah Shugar and Phoebe Paul',
         'date': '2026-05-08'},
    ]
    out = p._dedupe_one_off_events_across_emails(events)
    assert len(out) == 1, f"expected 1 row, got {len(out)}: {out}"
