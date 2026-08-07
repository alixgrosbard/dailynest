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


def test_activity_routing_prompt_carves_out_adult_content():
    """Pilot finding 2026-08-07: a tennis club newsletter (all 3 kids
    registered for 'tennis') had EVERY item -- including 'Adult New To
    Tennis Classes' and 'Fall Adult Leagues' -- attributed to all three
    kids by the model, because the ACTIVITY ROUTING instruction said
    'assign to that child... even when the email does not name the child
    explicitly' with no exception for content that is explicitly for the
    PARENT. This is a prompt-only fix (can't unit-test model behavior
    offline), so this test only pins that the exception instruction is
    actually present in what the model reads."""
    p = make_parser(known_children=[
        {'name': 'Brady', 'activities': 'tennis'},
        {'name': 'Cash', 'activities': 'tennis'},
        {'name': 'Harrison', 'activities': 'tennis'},
    ])
    rule, profiles_block = p._build_child_assignment_block()
    combined = (rule + profiles_block).lower()
    assert 'adult' in combined
    assert 'exception' in combined
    assert 'use "family"' in combined or "use 'family'" in combined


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

# ---------- shared-school override (prompt-level rule) --------------
#
# These tests cover the SHARED-SCHOOL OVERRIDE rule added to the
# CHILD ASSIGNMENT prompt block on 2026-05-27 (after diagnosing
# Heather Soffer's household at ECFS — 21 events to Charles, 0 to
# Luca, because the parser was picking the keyword-richer kid for
# school-wide content like "All School Shabbat Dinner").
#
# The tests verify the prompt assembly contains the rule text and
# the EXCEPTIONS subsection so it can't get accidentally removed
# by a future prompt edit. They don't exercise live Claude output —
# that needs an integration test against a real API key.


def _load_parser_source():
    """Read claude_parser.py source to verify the SHARED-SCHOOL
    OVERRIDE prompt block is present. The prompt is built inline in
    parse_emails via a giant f-string — there's no extractable helper,
    and the parser's runtime path needs a real Claude key. Source-
    substring tests give us regression coverage against accidental
    removal of the rule without the cost of a live integration test."""
    parser_path = os.path.join(
        os.path.dirname(__file__), '..', 'claude_parser.py'
    )
    with open(parser_path) as f:
        return f.read()


def test_shared_school_override_rule_in_source():
    """The SHARED-SCHOOL OVERRIDE rule must be present in the parser
    prompt. Locks the rule against accidental removal."""
    src = _load_parser_source()
    assert 'SHARED-SCHOOL OVERRIDE' in src, \
        "SHARED-SCHOOL OVERRIDE header missing from claude_parser.py — prompt regression"
    assert "2+ of this family's registered kids attend the SAME school" in src, \
        "Shared-school precondition missing"
    assert 'OVERRIDES per-kid keyword' in src, \
        "Keyword-override clause missing — the whole point of the rule"


def test_shared_school_override_exceptions_present():
    """The EXCEPTIONS subsection must list all three escape hatches so
    Claude doesn't over-route legitimately-kid-specific events to Family."""
    src = _load_parser_source()
    assert 'EXCEPTIONS' in src, "EXCEPTIONS section header missing"
    # Exception 1: explicit kid name in body
    assert 'explicitly names ONE kid' in src, "Exception 1 (kid-name) missing"
    # Exception 2: grade/class targets only one registered kid
    assert 'ONE grade or class that matches only ONE registered kid' in src, \
        "Exception 2 (single-grade) missing"
    # Exception 3: title-level kid attribution beats holiday phrase
    assert 'Memorial Day Soccer Game for Charles' in src, \
        "Exception 3 (title-named kid) missing — Charles example is the canonical illustration"


def test_shared_school_override_lists_heather_misattribution_phrases():
    """The signal-phrase list must include the specific phrases that
    Heather's 9 misattributed events tripped on. If a future prompt
    edit removes them, the same misattribution would silently return."""
    src = _load_parser_source()
    for phrase in [
        'All School',
        'school closed',
        'all grades',
        'early dismissal',
        'closing assembly',
        'memorial day',
        'family friday',
        'parent committee',
        'head of school',
    ]:
        assert phrase in src, (
            f'School-wide signal phrase "{phrase}" missing from prompt — '
            f'Heather-class regression possible'
        )


# ---------- proper-noun verifier hardening (A4) ---------------------
#
# Regression for the Aurora/Anaya class of bug: the parser sometimes
# substitutes a kid-friend name from history into a new event's title.
# Possessor-mismatch dedup guard catches one form (same-date
# collisions); this verifier catches the broader form where the
# extracted title contains a leading possessor that doesn't appear
# anywhere in the source email.


def test_proper_noun_grounding_blocks_aurora_when_source_says_anaya():
    """Title says Aurora, source says Anaya — verifier must reject."""
    p = make_parser(known_children=[{'name': 'Chloe'}])
    source = {
        'id': 'mid1',
        'subject': "Anaya's 7th Birthday Party!",
        'body': "You're invited to Anaya's birthday celebration on May 30.",
        'snippet': '',
    }
    title = "Aurora's 7th Birthday Party"
    assert not p._check_proper_noun_grounding(title, source), (
        'Aurora must not pass when source contains Anaya'
    )


def test_proper_noun_grounding_passes_when_source_matches():
    """Title and source both say Aurora — verifier must accept."""
    p = make_parser(known_children=[{'name': 'Chloe'}])
    source = {
        'id': 'mid2',
        'subject': "Aurora's birthday invite",
        'body': "Aurora is turning 7! Join us on April 12.",
        'snippet': '',
    }
    title = "Aurora's 7th Birthday Party"
    assert p._check_proper_noun_grounding(title, source), (
        'Aurora must pass when source contains Aurora'
    )


def test_proper_noun_grounding_word_boundary():
    """'Aurora' must not match 'Aurorist' or 'Aurorian' substrings."""
    p = make_parser(known_children=[{'name': 'Chloe'}])
    source = {
        'id': 'mid3',
        'subject': "Aurorist Society Annual Banquet",
        'body': "The Aurorian gathering is fascinating.",
        'snippet': '',
    }
    title = "Aurora's 7th Birthday Party"
    assert not p._check_proper_noun_grounding(title, source), (
        'Aurora must NOT match Aurorist/Aurorian via substring'
    )


def test_proper_noun_grounding_no_leading_possessor_passes():
    """Titles without a leading possessor (e.g. 'School closed') are
    unaffected by this check — they pass."""
    p = make_parser(known_children=[{'name': 'Chloe'}])
    source = {
        'id': 'mid4',
        'subject': 'School closure',
        'body': 'School will be closed Monday for Memorial Day.',
        'snippet': '',
    }
    title = "School closed for Memorial Day"
    assert p._check_proper_noun_grounding(title, source), (
        'titles without possessors must pass unconditionally'
    )


def test_proper_noun_grounding_case_insensitive():
    """'aurora' in lowercase body must still satisfy 'Aurora' in title."""
    p = make_parser(known_children=[{'name': 'Chloe'}])
    source = {
        'id': 'mid5',
        'subject': "fwd: aurora's invite",
        'body': "aurora is turning 7 soon!",
        'snippet': '',
    }
    title = "Aurora's 7th Birthday Party"
    assert p._check_proper_noun_grounding(title, source), (
        'case-insensitive match must succeed'
    )


def test_proper_noun_grounding_empty_source_fails_open():
    """If source has no subject/body/snippet, fail-open (return True)
    rather than reject — we can't prove the name isn't there."""
    p = make_parser(known_children=[{'name': 'Chloe'}])
    source = {'id': 'mid6', 'subject': '', 'body': '', 'snippet': ''}
    title = "Aurora's 7th Birthday Party"
    assert p._check_proper_noun_grounding(title, source), (
        'empty source must fail-open per verifier convention'
    )


def test_shared_school_override_appears_above_general_fallback():
    """The override must appear BEFORE the 'General fallback' rule in
    the prompt so Claude reads it first. Order matters — the model
    weights earlier rules more heavily."""
    src = _load_parser_source()
    override_pos = src.find('SHARED-SCHOOL OVERRIDE')
    fallback_pos = src.find('General fallback')
    assert override_pos > 0, "override rule missing entirely"
    assert fallback_pos > 0, "general fallback rule missing entirely"
    assert override_pos < fallback_pos, \
        "SHARED-SCHOOL OVERRIDE must appear before 'General fallback' — order matters"


def test_general_fallback_no_match_uses_unknown_not_family():
    """A sender/keyword match of ZERO registered kids must route to
    'Unknown', not 'Family' — anne.s.bruder's "Private Swim Lesson at
    JCC" anchor (a clearly single-kid activity from a provider that
    matched no registered kid's school/keywords got mislabeled
    "Family", directly contradicting the FAMILY vs UNKNOWN rule two
    paragraphs above it, which says Family is a positive signal, never
    a catch-all for ambiguity). Locks the fix against prompt regression."""
    src = _load_parser_source()
    fallback_start = src.find('General fallback')
    assert fallback_start > 0, "General fallback rule missing entirely"
    fallback_end = src.find('\n', src.find('\n', fallback_start) + 1) + 400
    fallback_block = src[fallback_start:fallback_end]
    assert 'matches none, use "Unknown"' in fallback_block, (
        'no-match branch must say Unknown, not Family — '
        'got: ' + fallback_block[:200]
    )
    assert 'matches none, use "Family"' not in fallback_block, (
        'the old contradictory Family-on-no-match wording must be gone'
    )


def test_relative_day_prose_clause_in_rule_2a():
    """Rule 2a must tell the model that relative-day WORDS (not just the
    structured date) go stale — the 2026-07-17 air-quality incident: a
    description saying 'Tomorrow (Fri Jul 17)' rendered ON Friday Jul 17.
    Locks the clause against prompt regression."""
    src = _load_parser_source()
    assert 'NEVER carry "today", "tomorrow", or "tonight" into the output text' in src, \
        'rule-2a prose clause missing — relative-day words would go stale again'
    assert 'Red Day" rendered' in src or 'rendered\n     ON Friday Jul 17' in src, \
        'the anchoring incident example is gone from rule 2a'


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
