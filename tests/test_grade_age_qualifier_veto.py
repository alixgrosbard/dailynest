"""FIX 1 — an explicit AGE qualifier disqualifies a numeric range from being
read as a GRADE range (GRADE_AGE_QUALIFIER_VETO, default OFF).

Measured 2026-08-03: of 107 events hidden as grade_mismatch over 30 days across
16 users, 50 (47%) were age bands misparsed as grade bands. "Ages 6-10"
expanded to grades 6,7,8,9,10 and excluded the 1st grader the program is
exactly for.

Every specimen below is a verified production title. Each is asserted in BOTH
flag states: OFF reproduces the bug byte-for-byte (so the flag is a real
one-flip rollback), ON keeps the item.

The flag must NOT weaken the guard's real job. "Grades 3-8" and "3rd-5th Grade"
still expand, and a genuinely out-of-grade item is still hidden.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import grade_utils
from grade_utils import apply_grade_mismatch_guard, _all_grades_in_title

import pytest


# The five verified production specimens (parent's replay through the real
# guard), with the grade band each was wrongly read as.
AGE_BAND_SPECIMENS = [
    "Sports: Little Aces Golf Academy (Ages 6-10)",
    "Water Safety Instruction (Ages 7-14)",
    "Summer Fun Camp (Ages 5-12)",
    "AGUA Swim Team Tryout (Ages 6-8 only)",
    "Ready-Set-Crawl Class (7-10 Months)",
]

# Other age-qualifier phrasings the ONE RULE has to cover, so the fix is a
# class fix and not a list of the five titles we happened to measure.
MORE_AGE_BANDS = [
    "Soccer Clinic 3-7 yrs",
    "Little Sluggers 6-8 years",
    "Basketball Skills 6-8 y/o",
    "Toddler Tumble 18-24 mo",
    "Infant Music 6-12 weeks",
    "Chess Club, age range: 6-10",
    "Gymnastics for aged 5-9",
]

# Titles that name real grades and must keep expanding in BOTH flag states.
REAL_GRADE_TITLES = {
    "Grades 3-8 Assembly": {'3rd grade', '8th grade', '5th grade'},
    "3rd-5th Grade Concert": {'3rd grade', '4th grade', '5th grade'},
    "Grades K-5 Field Day": {'kindergarten', '5th grade'},
    "K-12 No classes": {'kindergarten', '12th grade'},
    "5th Grade Celebration": {'5th grade'},
    "Grade 5 Band Concert": {'5th grade'},
    "6 to 8 Grade Dance": {'6th grade', '8th grade'},
}


def _on(monkeypatch):
    monkeypatch.setenv('GRADE_AGE_QUALIFIER_VETO', '1')
    # The older narrow veto stays OFF so these tests measure THIS flag alone.
    monkeypatch.delenv('GRADE_AGE_VETO_ENABLED', raising=False)


def _off(monkeypatch):
    monkeypatch.delenv('GRADE_AGE_QUALIFIER_VETO', raising=False)
    monkeypatch.delenv('GRADE_AGE_VETO_ENABLED', raising=False)


def _verdict(title, kid_grade):
    kept, filtered = apply_grade_mismatch_guard(
        [{'title': title, 'child': 'Kid'}], [kid_grade],
        item_kind='event', kid_grades={'Kid': kid_grade})
    return 'kept' if (kept and not filtered) else 'filtered'


# ---- the rule, at the extraction layer ----

@pytest.mark.parametrize('title', AGE_BAND_SPECIMENS + MORE_AGE_BANDS)
def test_age_band_yields_no_grades_when_on(monkeypatch, title):
    _on(monkeypatch)
    assert _all_grades_in_title(title) == [], (
        f"age band still expanded into grades: {title!r}")


@pytest.mark.parametrize('title', AGE_BAND_SPECIMENS)
def test_age_band_does_expand_when_off(monkeypatch, title):
    """OFF reproduces the measured bug — proves the flag is the whole fix."""
    _off(monkeypatch)
    assert _all_grades_in_title(title), (
        f"expected the OFF-state bug for {title!r}; if this fails the fix "
        f"leaked outside the flag")


def test_months_range_never_yields_grades_when_on(monkeypatch):
    _on(monkeypatch)
    assert _all_grades_in_title("Ready-Set-Crawl Class (7-10 Months)") == []
    assert _all_grades_in_title("Baby & Me 7-10 months") == []


@pytest.mark.parametrize('title,expected', sorted(REAL_GRADE_TITLES.items()))
def test_real_grade_ranges_still_expand_when_on(monkeypatch, title, expected):
    _on(monkeypatch)
    got = set(_all_grades_in_title(title))
    assert expected <= got, f"{title!r} lost grades: expected {expected} <= {got}"


@pytest.mark.parametrize('title,expected', sorted(REAL_GRADE_TITLES.items()))
def test_real_grade_ranges_identical_in_both_states(monkeypatch, title, expected):
    """OFF/ON byte-identity for every non-age-qualified title."""
    _off(monkeypatch)
    before = sorted(_all_grades_in_title(title))
    _on(monkeypatch)
    after = sorted(_all_grades_in_title(title))
    assert before == after, f"{title!r} moved with the flag: {before} -> {after}"


def test_both_bands_in_one_title_are_judged_separately(monkeypatch):
    """A grade range and an age band can share a title; each range is judged on
    its own adjacent qualifier, so this is not a title-wide veto."""
    _on(monkeypatch)
    got = set(_all_grades_in_title("Grades K-5 (ages 5-11) Picnic"))
    assert 'kindergarten' in got and '5th grade' in got
    # 5-11 vetoed, so nothing above 5th sneaks in from the age band.
    assert '11th grade' not in got and '9th grade' not in got


# ---- the rule, end to end through the guard ----

@pytest.mark.parametrize('title', AGE_BAND_SPECIMENS)
def test_specimen_kept_for_first_grader_when_on(monkeypatch, title):
    _on(monkeypatch)
    assert _verdict(title, '1st grade') == 'kept'


@pytest.mark.parametrize('title', [
    "Sports: Little Aces Golf Academy (Ages 6-10)",
    "Water Safety Instruction (Ages 7-14)",
    "Summer Fun Camp (Ages 5-12)",
    "AGUA Swim Team Tryout (Ages 6-8 only)",
])
def test_specimen_hidden_for_first_grader_when_off(monkeypatch, title):
    """The measured production behavior, pinned. A 1st grader is excluded from
    content aimed at her own age."""
    _off(monkeypatch)
    assert _verdict(title, '1st grade') == 'filtered'


def test_guard_still_hides_a_genuinely_out_of_grade_item(monkeypatch):
    _on(monkeypatch)
    assert _verdict('5th Grade Overnight Camp', '1st grade') == 'filtered'
    assert _verdict('Grades 6-8 Dance', '1st grade') == 'filtered'


def test_guard_still_keeps_an_in_range_grade_item(monkeypatch):
    _on(monkeypatch)
    assert _verdict('Grades K-8 Assembly', '2nd grade') == 'kept'


def test_older_narrow_veto_is_unchanged_by_this_flag(monkeypatch):
    """GRADE_AGE_VETO_ENABLED keeps its own semantics: flipping the new flag
    must not move a deployment where only the old one is set."""
    monkeypatch.delenv('GRADE_AGE_QUALIFIER_VETO', raising=False)
    monkeypatch.setenv('GRADE_AGE_VETO_ENABLED', '1')
    assert _all_grades_in_title('Summer Camp (Ages 3-7)') == []
    # The old flag's known blind spot, still blind: months.
    assert _all_grades_in_title('Ready-Set-Crawl Class (7-10 Months)') != []


def test_veto_is_fail_open_on_a_broken_input(monkeypatch):
    _on(monkeypatch)

    class _Boom:
        def start(self):
            raise RuntimeError('boom')

    # A malformed match object must not raise into the pipeline; it falls back
    # to "not an age band", i.e. today's behavior.
    assert grade_utils._range_is_age_qualified('Ages 6-10', _Boom()) is False
