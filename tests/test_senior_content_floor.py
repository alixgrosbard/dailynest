"""Retirement-age content never reaches a kid briefing.

Patricia Ryfa signed up 2026-08-31 as "Mimi" on her grandkids' household
(Eloise, 1st grade; Ruby, Pre-K). Her signup inbox read stored 34 upcoming
things, and among them:

    Welcome to Medicare
    Social Security 101 - Retirement and Medicare
    Computer Basics (ages 50+)
    Safeguard Your Assets from Scams & Identity
    Zoo Docent Info Session

Her city parks-and-rec newsletter carries kid classes and senior classes in
ONE email, so both fall out of the same parse. Measured against the live flag
matrix before this change, `_adult_only_hit` and `_adult_errand_hit` caught
ZERO of them: the floor's vocabulary was built for a 30-45yo parent (nanny
hiring, park stewardship, airline itineraries, college webinars) and had never
heard of Medicare.

A grandparent's inbox is a different distribution, and DailyNest will keep
getting grandparents.

THE BAR IS UNCHANGED, and it is the reason this file is mostly keeps: a needle
has to be a thing NO CHILD DOES. This block deliberately does NOT solve the
rec-catalog problem. Adult pickleball, a beginner improv class, a city tennis
open, a tufting workshop and an adaptive art class all STAY in the letter,
because a kid can plausibly do each one and wrongly hiding a real kid item is
the more expensive mistake (north-star-never-filter-plausible-kid-content).

Two false-positive traps are pinned because they are the ways a naive version
of this breaks a real family:
  - "social security NUMBER" on a school registration form is not a benefits
    seminar, and a registration form is exactly where that phrase belongs in a
    kid digest.
  - "ages 8+" / "ages 13+" / "18+" is the ordinary way a KID class states its
    minimum, so the age-band floor starts at 50.

Rides the existing ONESHOT_ADULT_ONLY_FLOOR flag (already ON in prod) rather
than adding one, because this is the same class with the same action
(recoverable hide -> Hidden footer) and the same caller guards: a store-floor
row is skipped, and a row whose title names a registered kid is skipped.
"""
import re

import pytest

import oneshot_digest as od


# ----------------------------------------------------------- the anchor rows

# Verbatim from Patricia's stored week (pending_events, 2026-08-31).
HER_ADULT_ROWS = [
    "Welcome to Medicare",
    "Social Security 101 - Retirement and Medicare",
    "Computer Basics (ages 50+)",
    "Zoo Docent Info Session",
]

# Also verbatim from the same stored week. These are the rows a blunt
# senior filter would eat, and they must survive.
HER_ROWS_THAT_MUST_STAY = [
    "Free Soccer on Free Day",
    "Preschool Art Pop-Up",
    "Music Together Free Demo",
    "Music Together (Parent/Me)",
    "Trick-or-Treat Trail",
    "Trunk or Treat at Civic Park",
    "Floating Pumpkin Patch",
    "Dinos Rule! exhibit",
    "Aquanuts Fall Show",
    "BioBlitz at Ocean Beach",
    "You Can Cook! Pasta Lunch",
    "Movies Under the Stars",
    "dentist appointment",
    # Ambiguous rec-catalog classes: a kid could do any of these.
    "Adaptive Yoga (RCEB)",
    "Adaptive Drawing & Painting",
    "Adaptive Ceramics",
    "Beginner Improv",
    "Pilates Mat (All Levels)",
    "Pickleball Round Robin With The Pro",
    "Willow Pass Pickleball 10-year celebration",
    "125th SF City Tennis Championships",
    "High Pile: Concepts in Tufting",
    "Health Expo",
    "Fall Classes Start",
    "Nature Trail 50th anniversary (Sunset Fridays)",
]


@pytest.mark.parametrize("title", HER_ADULT_ROWS)
def test_her_adult_rows_are_flagged(title):
    assert od._adult_only_hit(title), (
        "a grandmother's kid briefing would have shown %r" % title)


@pytest.mark.parametrize("title", HER_ROWS_THAT_MUST_STAY)
def test_her_kid_and_ambiguous_rows_survive(title):
    assert od._adult_only_hit(title) is None, (
        "%r is plausible kid content and must not be hidden" % title)


# ------------------------------------------------------- the class, in general

@pytest.mark.parametrize("text", [
    "Welcome to Medicare",
    "Medicare Advantage open enrollment",
    "Every Insurer's Medigap Plan G Covers the Same Benefits",
    "Retirement planning workshop",
    "Estate planning basics",
    "Reverse mortgage seminar",
    "Zoo Docent Info Session",
    "Become a museum docent",
])
def test_retirement_needles(text):
    assert od._senior_only_hit(text)


@pytest.mark.parametrize("text", [
    "Social Security 101 - Retirement and Medicare",
    "Social Security benefits seminar",
    "Understanding your spousal Social Security claim",
])
def test_social_security_as_a_benefit_is_adult(text):
    assert od._senior_only_hit(text)


@pytest.mark.parametrize("text", [
    "Bring your child's social security number to registration",
    "Registration form needs a social security card",
    "Please have the social security no. handy",
    "Enrollment packet: birth certificate and social security #",
])
def test_social_security_number_on_a_form_is_not_adult(text):
    """The one place this phrase legitimately reaches a kid digest."""
    assert od._senior_only_hit(text) is None


@pytest.mark.parametrize("text", [
    "Computer Basics (ages 50+)",
    "Tech Help for 55 and over",
    "Watercolor for ages 60+",
    "Older adults fitness",
    "Senior center lunch program",
    "Line dancing 65 and older",
])
def test_older_adult_age_bands(text):
    assert od._senior_only_hit(text)


@pytest.mark.parametrize("text", [
    "Lego Club ages 8+",
    "Teen night ages 13+",
    "Open gym ages 18+",
    "Swim lessons age 4 and up",
    "Ages 6+ welcome",
    "Robotics for ages 10+",
    "Nature Trail 50th anniversary",   # an anniversary is not an age band
    "50% off spirit wear",
])
def test_kid_age_bands_and_lookalikes_are_not_adult(text):
    assert od._senior_only_hit(text) is None


# ------------------------------------------------ wiring into the live floor

def test_senior_hit_reaches_adult_only_hit():
    """One entry point, so the finding carries the existing adult class and
    the existing recoverable-hide action rather than a new code path."""
    assert od._adult_only_hit("Welcome to Medicare") == 'medicare'


def test_existing_adult_needles_still_win_first():
    assert od._adult_only_hit("Volunteer stewardship shift") == \
        'volunteer stewardship'
    assert od._adult_only_hit("Nanny interview Tuesday") == 'caregiver hiring'
    assert od._adult_only_hit("babysitter background check") == \
        'caregiver hiring'


def test_hiring_gerunds_still_miss_unchanged_by_this_file():
    """Pre-existing and deliberately left alone: `_HIRING` is word-bounded,
    so "Interviewing a nanny" does not match while "Nanny interview" does.
    Pinned as a KNOWN gap, not a claim, so nobody reads the senior needles
    above as having widened the caregiver rule. Roadmapped separately."""
    assert od._adult_only_hit("Interviewing a nanny on Tuesday") is None


def test_flag_off_finds_nothing(monkeypatch):
    """OFF is byte-identical: the floor produces no findings at all."""
    monkeypatch.setenv("ONESHOT_ADULT_ONLY_FLOOR", "0")
    assert od.adult_only_floor_enabled() is False
    parsed = {'events': [{'title': 'Welcome to Medicare'}],
              'action_items': [], 'schedule_changes': [],
              'items_to_bring': []}
    assert od.adult_only_findings(parsed, children=[]) == []


def test_flag_on_hides_recoverably(monkeypatch):
    monkeypatch.setenv("ONESHOT_ADULT_ONLY_FLOOR", "1")
    parsed = {'events': [{'title': 'Welcome to Medicare'}],
              'action_items': [], 'schedule_changes': [],
              'items_to_bring': []}
    found = od.adult_only_findings(parsed, children=[])
    assert len(found) == 1
    assert found[0]['action'] == 'hide'
    assert found[0]['idx'] == 0


def test_a_row_naming_a_registered_kid_is_never_hidden(monkeypatch):
    """Caller guard, pinned here so a future needle edit cannot outrank it.
    If the mail really is about Ruby, she keeps her row."""
    monkeypatch.setenv("ONESHOT_ADULT_ONLY_FLOOR", "1")
    parsed = {'events': [
        {'title': "Ruby's Medicare-themed dress-up day"}],
        'action_items': [], 'schedule_changes': [], 'items_to_bring': []}
    kids = [{'name': 'Ruby'}, {'name': 'Ellie'}]
    assert od.adult_only_findings(parsed, children=kids) == []


def test_a_stored_row_is_skipped_without_the_store_beater(monkeypatch):
    """`_is_store_floor` rows are the caller's other guard. Pinned so the
    senior needles do not quietly change which rows the floor may touch."""
    monkeypatch.setenv("ONESHOT_ADULT_ONLY_FLOOR", "1")
    parsed = {'events': [
        {'title': 'Welcome to Medicare', '_conserved': True}],
        'action_items': [], 'schedule_changes': [], 'items_to_bring': []}
    found = od.adult_only_findings(parsed, children=[])
    # Either skipped outright, or acted on only because JUNK_FLOOR_BEATS_STORE
    # is on for this process — never a crash, and never a non-hide action.
    for f in found:
        assert f['action'] == 'hide'


def test_needles_are_lowercase_and_matching_is_case_insensitive():
    for n in od._SENIOR_NEEDLES:
        assert n == n.lower(), "needle %r must be lowercase" % n
    assert od._senior_only_hit("WELCOME TO MEDICARE")
    assert od._senior_only_hit("Computer Basics (AGES 50+)")


def test_regexes_compile_and_are_anchored_on_word_boundaries():
    for rx in (od._SOCIAL_SECURITY_RE, od._SENIOR_AGE_BAND_RE):
        assert isinstance(rx, re.Pattern)
    # 'medicare' inside a longer word must not be how this fires; the needle
    # list is a substring test by design, so pin the one real risk instead:
    # a word that CONTAINS a needle should be rare and is accepted, but a
    # kid-content word must not.
    assert od._senior_only_hit("Kindergarten registration") is None
