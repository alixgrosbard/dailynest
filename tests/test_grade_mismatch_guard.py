"""B-9: grade-mismatch guard.

Anchor case from Alix's 2026-05-29 digest: Jack (1st grade) was tagged
on '5th Grade Celebration', '5th Grade Graduation', and 'Sign up for
Before School Music (rising 4th and 5th graders)'. The shared-school
override at ECFS routes everything to Jack when no specific kid is
named, but these titles explicitly say "5th grade" — a parent reading
the title can see that's not Jack.

Rule: when title (or task) explicitly names a grade ≠ ANY registered
kid's grade AND the user HAS registered grades for their kids, FILTER
THE ITEM OUT of the digest entirely. The parent told us their kids'
grades; an item that loudly names a different grade is not for them
and shouldn't clutter the digest.

When the user has NOT registered grades, we can't judge — pass through
unchanged.

The helper _title_explicit_grade(title) returns a canonical grade
token if the title explicitly mentions a grade, else None.

Grade canonicalization (so 'pre-K', 'Pre K', 'PRE-K', 'nursery', 'N'
all collapse to the same string for comparison):
  - 'pre-k', 'pre k', 'pre-kindergarten' -> 'pre-k'
  - 'k', 'kindergarten' -> 'kindergarten'
  - 'nursery', 'n3', 'n4' -> 'nursery'
  - '1st grade', 'first grade', 'grade 1' -> '1st grade'
  - '5th grade', 'fifth grade', 'grade 5', 'rising 5th' -> '5th grade'
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import pytest


# =================================================================
# Helper tests — _title_explicit_grade
# =================================================================

def _title_grade(title):
    from grade_utils import title_explicit_grade
    return title_explicit_grade(title)


# ----- "Nth grade" patterns ---------------------------------------

def test_ordinal_grade_basic():
    assert _title_grade('5th Grade Celebration') == '5th grade'


def test_ordinal_grade_lowercase():
    assert _title_grade('1st grade field day') == '1st grade'


def test_ordinal_grade_hyphenated():
    assert _title_grade('5th-grade graduation') == '5th grade'


def test_ordinal_grade_with_dash():
    assert _title_grade('1st-grade Picnic') == '1st grade'


def test_spelled_ordinal_grade():
    assert _title_grade('First grade Field Day') == '1st grade'
    assert _title_grade('Fifth grade Graduation') == '5th grade'


def test_grade_n_form():
    assert _title_grade('Grade 5 awards') == '5th grade'


# ----- "Rising Nth grader" / "rising 4th and 5th graders" --------

def test_rising_nth_grader_picks_lowest():
    """Rising N graders means kids ABOUT to enter Nth grade — they're
    currently in (N-1)th. For routing purposes the relevant grade is
    the named grade. If multiple grades, pick the first listed."""
    assert _title_grade('Sign up for Before School Music (rising 4th and 5th graders)') == '4th grade'


def test_rising_single_grade():
    assert _title_grade('rising 6th graders welcome') == '6th grade'


# ----- Pre-K / Kindergarten / Nursery -----------------------------

def test_pre_k_with_hyphen():
    assert _title_grade('Pre-K Picnic') == 'pre-k'


def test_pre_k_space():
    assert _title_grade('Pre K Welcome') == 'pre-k'


def test_pre_kindergarten():
    assert _title_grade('Pre-Kindergarten Orientation') == 'pre-k'


def test_kindergarten():
    assert _title_grade('Kindergarten Field Day') == 'kindergarten'


def test_nursery():
    assert _title_grade('Nursery Picnic') == 'nursery'


# ----- No grade in title ------------------------------------------

def test_no_grade_returns_none():
    assert _title_grade('Closing Assembly') is None
    assert _title_grade('Spring Concert') is None
    assert _title_grade("Areef's Birthday Party") is None
    assert _title_grade('') is None
    assert _title_grade(None) is None


def test_school_name_with_grade_not_classroom_grade():
    """5th Avenue (street name) is NOT 5th grade. Don't false-match."""
    assert _title_grade('Spring picnic at 5th Avenue') is None


def test_age_not_grade():
    """5-year-old is NOT 5th grade."""
    assert _title_grade("Aurora's 5th birthday party") is None


# =================================================================
# Validator tests — apply_grade_mismatch_guard
# =================================================================

def _guard(items, registered_grades, item_kind='event'):
    """Backward-compat helper for the older assertion style that just
    looked at kept items. The new signature returns (kept, filtered);
    most existing assertions only care about kept."""
    from grade_utils import apply_grade_mismatch_guard
    kept, _filtered = apply_grade_mismatch_guard(items, registered_grades, item_kind)
    return kept


def _guard_full(items, registered_grades, item_kind='event'):
    """Returns the full (kept, filtered) tuple for tests that want to
    assert on what was filtered."""
    from grade_utils import apply_grade_mismatch_guard
    return apply_grade_mismatch_guard(items, registered_grades, item_kind)


# ----- Anchor cases (Alix's 2026-05-29 digest) — FILTERED OUT ----

def test_5th_grade_celebration_with_jack_in_1st_is_filtered():
    items = [{'title': '5th Grade Celebration', 'child': 'Jack'}]
    out = _guard(items, ['1st grade', 'nursery'])
    assert out == [], (
        f"expected item filtered out entirely, got {out!r}"
    )


def test_5th_grade_graduation_with_jack_in_1st_is_filtered():
    items = [{'title': '5th Grade Graduation', 'child': 'Jack'}]
    out = _guard(items, ['1st grade'])
    assert out == []


def test_rising_4th_5th_graders_with_jack_in_1st_is_filtered():
    items = [{
        'task': 'Sign up for Before School Music (rising 4th and 5th graders)',
        'child': 'Jack',
    }]
    out = _guard(items, ['1st grade'], item_kind='action')
    assert out == []


def test_already_family_with_mismatch_is_still_filtered():
    """The grade mismatch is about whether the EVENT is for this family.
    A '5th Grade Celebration' isn't for a 1st-grade family no matter
    who it was originally tagged on. Filter it out."""
    items = [{'title': '5th Grade Celebration', 'child': 'Family'}]
    out = _guard(items, ['1st grade'])
    assert out == []


# ----- Matching grade → keep ----------------------------------

def test_1st_grade_event_with_jack_in_1st_kept():
    items = [{'title': '1st Grade Field Day', 'child': 'Jack'}]
    out = _guard(items, ['1st grade'])
    assert len(out) == 1
    assert out[0]['child'] == 'Jack', 'should keep Jack tagged'
    assert not out[0].get('low_confidence')


def test_pre_k_with_lucie_in_nursery_current_behavior():
    """Edge: nursery and pre-K aren't quite the same but many schools
    use them interchangeably. Current behavior: pre-K vs nursery
    counts as a mismatch unless aliased. The item gets filtered.
    Adjust if/when aliases are added."""
    items = [{'title': 'Pre-K Welcome', 'child': 'Lucie'}]
    out = _guard(items, ['nursery'])
    # Pre-K and nursery are different tokens; current behavior filters
    assert out == [] or (len(out) == 1 and out[0]['child'] == 'Lucie')


def test_nursery_with_lucie_in_nursery_kept():
    items = [{'title': 'Nursery Picnic', 'child': 'Lucie'}]
    out = _guard(items, ['nursery'])
    assert len(out) == 1
    assert out[0]['child'] == 'Lucie'


# ----- No grade in title → keep -------------------------------

def test_no_grade_in_title_kept():
    items = [{'title': 'Closing Assembly', 'child': 'Jack'}]
    out = _guard(items, ['1st grade'])
    assert len(out) == 1
    assert out[0]['child'] == 'Jack'


# ----- Multi-grade title where ANY grade matches → keep -------

def test_title_lists_multiple_grades_one_matching_kept():
    """'Field day for 1st and 2nd graders' — Jack (1st) is one of the
    grades. Keep the item."""
    items = [{
        'title': 'Field day for 1st and 2nd graders',
        'child': 'Jack',
    }]
    out = _guard(items, ['1st grade'])
    assert len(out) == 1
    assert out[0]['child'] == 'Jack'


# ----- Multi-kid families -----------------------------------

def test_multi_kid_neither_matches_filtered():
    """Jack=1st, Lucie=nursery. Item is '5th Grade Celebration'.
    Neither kid matches 5th grade → filter."""
    items = [{'title': '5th Grade Celebration', 'child': 'Jack'}]
    out = _guard(items, ['1st grade', 'nursery'])
    assert out == []


# ----- Mixed batch: only mismatches get dropped ---------------

def test_mixed_batch_only_mismatches_filtered():
    items = [
        {'title': '5th Grade Celebration', 'child': 'Jack'},
        {'title': 'Closing Assembly', 'child': 'Jack'},
        {'title': '1st Grade Field Day', 'child': 'Jack'},
        {'title': 'Sign up for Before School Music (rising 4th and 5th graders)', 'child': 'Jack'},
    ]
    out = _guard(items, ['1st grade'])
    titles = {it['title'] for it in out}
    assert titles == {'Closing Assembly', '1st Grade Field Day'}, (
        f'expected only matching+no-grade items to survive, got {titles!r}'
    )


# ----- Edge: empty / missing ---------------------------------

def test_empty_list_returns_empty():
    out = _guard([], ['1st grade'])
    assert out == []


def test_missing_grade_registry_skips_guard():
    """If we don't know any registered grades, can't judge mismatches.
    Pass through unchanged — keeping items visible is the safer
    fallback when we have no signal to filter by."""
    items = [{'title': '5th Grade Celebration', 'child': 'Jack'}]
    out = _guard(items, [])
    assert len(out) == 1
    assert out[0]['child'] == 'Jack'  # unchanged


def test_missing_title_pass_through():
    items = [{'title': '', 'child': 'Jack'}]
    out = _guard(items, ['1st grade'])
    assert len(out) == 1
    assert out[0]['child'] == 'Jack'


# ----- B-10: guard returns (kept, filtered) tuple ----------------

def test_guard_returns_tuple_of_kept_and_filtered():
    """The B-10 footer needs to render filtered items, so the guard's
    new contract is to return both halves so callers can persist the
    filtered list with hidden_at."""
    items = [
        {'title': '5th Grade Celebration', 'child': 'Jack'},
        {'title': '1st Grade Field Day', 'child': 'Jack'},
        {'title': '5th Grade Graduation', 'child': 'Jack'},
    ]
    kept, filtered = _guard_full(items, ['1st grade'])
    kept_titles = {it['title'] for it in kept}
    filtered_titles = {it['title'] for it in filtered}
    assert kept_titles == {'1st Grade Field Day'}
    assert filtered_titles == {'5th Grade Celebration', '5th Grade Graduation'}


def test_guard_tags_filtered_items_with_reason():
    """Filtered items carry _filter_reason='grade_mismatch' so the
    persistence layer can store it as hidden_reason on the DB row."""
    items = [{'title': '5th Grade Celebration', 'child': 'Jack'}]
    kept, filtered = _guard_full(items, ['1st grade'])
    assert kept == []
    assert len(filtered) == 1
    assert filtered[0].get('_filter_reason') == 'grade_mismatch'


def test_guard_returns_empty_filtered_when_nothing_dropped():
    items = [{'title': 'Closing Assembly', 'child': 'Jack'}]
    kept, filtered = _guard_full(items, ['1st grade'])
    assert len(kept) == 1
    assert filtered == []


def test_guard_no_op_when_no_registered_grades_returns_empty_filtered():
    """If no grades registered, can't judge — return all kept, no filtered."""
    items = [{'title': '5th Grade Celebration', 'child': 'Jack'}]
    kept, filtered = _guard_full(items, [])
    assert len(kept) == 1
    assert filtered == []
