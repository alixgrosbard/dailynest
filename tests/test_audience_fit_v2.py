"""AUDIENCE_FIT_V2 (unset = ON) — the wrong-kid code check widened.

Five real wrong-kid rows from sent letters (2026-08-23), each slipping a hole
in the v1 audience-fit vocabulary. All five were reproduced against v1 before
this shipped:

  - joshmohrer: "Baby Buds (ages 3-12 months)" tagged Lily (7th grade). v1
    read the MONTHS range as YEARS 3-12, which FIT both kids — an actively
    wrong parse, not just a miss.
  - lindsay: "River Cats Age 6" tagged Caroline (K) AND Corbett (4th). A
    single age never parsed, and the veto only acted when EVERY tagged kid
    contradicted — no way to strip just the wrong sibling.
  - beckykatzdavis: SAT prep / an internship tagged Millie (pre-K).
    High-school vocabulary was not an age signal at all.
  - courtney: "Geffen Academy: ..." to-dos tagged Kinsley, who attends New
    West Charter (Geffen is Carter's school). The row's own school name was
    never compared to the roster.
  - kwalsh: "U7 Girls" tagged Eloise (1st) and Ruby (pre-K) — both genuinely
    under 7, so age cannot decide. Documented as the case v2 correctly does
    NOT touch.

The action is BLANK or SUBSET-STRIP, never a guess and never a hide — the row
always survives. OFF must stay byte-identical to pre-v2 behavior.
"""
import copy
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import attribution_rules as AR                                    # noqa: E402


@pytest.fixture
def v2_on(monkeypatch):
    monkeypatch.setenv('AUDIENCE_FIT_V2', '1')


@pytest.fixture
def v2_off(monkeypatch):
    monkeypatch.setenv('AUDIENCE_FIT_V2', '0')


def _run(roster, row, subject='', body=''):
    parsed = {'events': [dict(row)], 'action_items': []}
    lookup = {}
    gid = row.get('gmail_id')
    if gid:
        lookup[gid] = {'subject': subject, 'body': body}
    n, details = AR.apply_audience_fit_veto(
        parsed, roster, source_lookup=lookup or None)
    return parsed['events'][0], n, details


# ---------------------------------------------------------------------------
# The five anchor cases
# ---------------------------------------------------------------------------

JOSH = [{'name': 'Hannah', 'grade': 4}, {'name': 'Lily', 'grade': 7}]
LINDSAY = [{'name': 'Caroline', 'grade': 0}, {'name': 'Corbett', 'grade': 4}]
BECKY = [{'name': 'Millie', 'grade': -1}, {'name': 'Oliver', 'grade': 1}]
COURTNEY = [
    {'name': 'Carter', 'grade': 9, 'school': 'Geffen'},
    {'name': 'Easton', 'grade': 3, 'school': 'Curtis'},
    {'name': 'Kinsley', 'grade': 9, 'school': 'New West Charter'},
]
KWALSH = [{'name': 'Eloise', 'grade': 1}, {'name': 'Ruby', 'grade': -1}]


def test_v2_default_is_on(monkeypatch):
    monkeypatch.delenv('AUDIENCE_FIT_V2', raising=False)
    assert AR.audience_fit_v2_enabled() is True
    monkeypatch.setenv('AUDIENCE_FIT_V2', '0')
    assert AR.audience_fit_v2_enabled() is False


def test_baby_months_band_blanks(v2_on):
    row = {'title': 'Baby Buds (ages 3-12 months) fall session',
           'child': 'Lily', 'gmail_id': 'g1'}
    it, n, details = _run(JOSH, row, 'Fall programs',
                          'Baby Buds for ages 3-12 months.')
    assert n == 1
    assert it['child'] == ''
    assert details[0]['reason'] == 'age_band_0_1'


def test_single_age_strips_wrong_sibling_keeps_fitter(v2_on):
    row = {'title': 'River Cats Age 6 swim practice',
           'child': 'Caroline,Corbett', 'gmail_id': 'g2'}
    it, n, details = _run(LINDSAY, row, 'River Cats Age 6 team',
                          'Practice for our Age 6 group.')
    assert n == 1
    assert it['child'] == 'Caroline'
    assert 'age_band_subset' in details[0]['reason']


def test_high_school_words_blank_prek_kid(v2_on):
    row = {'title': 'SAT prep and GHS grant deadline',
           'child': 'Millie', 'gmail_id': 'g3'}
    it, n, _ = _run(BECKY, row, 'GHS newsletter',
                    'SAT prep sessions and the Himes internship are open.')
    assert n == 1
    assert it['child'] == ''


def test_school_conflict_blanks(v2_on):
    row = {'title': 'Geffen Academy: 8 Count audition forms due',
           'child': 'Kinsley', 'gmail_id': 'g4'}
    it, n, details = _run(COURTNEY, row, 'Geffen Academy update',
                          'Audition forms are due Friday.')
    assert n == 1
    assert it['child'] == ''
    assert details[0]['reason'].startswith('school_conflict:')


def test_u7_fitting_both_girls_untouched(v2_on):
    # Both kids genuinely fit U7 — age cannot decide; v2 must not touch it.
    row = {'title': 'U7 Girls Ray soccer picture day',
           'child': 'Eloise,Ruby', 'gmail_id': 'g5'}
    it, n, _ = _run(KWALSH, row, 'Ray FC picture day',
                    'U7 Girls picture day Saturday.')
    assert n == 0
    assert it['child'] == 'Eloise,Ruby'


# ---------------------------------------------------------------------------
# OFF = byte-identical
# ---------------------------------------------------------------------------

def test_off_leaves_all_five_untouched(v2_off):
    cases = [
        (JOSH, {'title': 'Baby Buds (ages 3-12 months) fall session',
                'child': 'Lily', 'gmail_id': 'g1'}),
        (LINDSAY, {'title': 'River Cats Age 6 swim practice',
                   'child': 'Caroline,Corbett', 'gmail_id': 'g2'}),
        (BECKY, {'title': 'SAT prep and GHS grant deadline',
                 'child': 'Millie', 'gmail_id': 'g3'}),
        (COURTNEY, {'title': 'Geffen Academy: 8 Count audition forms due',
                    'child': 'Kinsley', 'gmail_id': 'g4'}),
    ]
    for roster, row in cases:
        before = copy.deepcopy(row)
        it, n, _ = _run(roster, row, 'newsletter', 'no kid names here')
        assert n == 0, row['title']
        assert it['child'] == before['child'], row['title']


def test_off_v1_behavior_still_fires_on_v1_vocabulary(v2_off):
    # The pre-v2 U18 blank keeps working with the flag off.
    row = {'title': 'Thunder United U18 game', 'child': 'Eloise',
           'gmail_id': 'g6'}
    it, n, _ = _run(KWALSH, row, 'Club schedule', 'U18 game Sunday.')
    assert n == 1
    assert it['child'] == ''


# ---------------------------------------------------------------------------
# False-positive guards
# ---------------------------------------------------------------------------

def test_surname_collision_is_not_a_school_conflict(v2_on):
    # "Coach Curtis" is a person; Curtis (Easton's school) must not read as
    # a school without a school word attached.
    row = {'title': 'Coach Curtis rescheduled practice to Tuesday',
           'child': 'Kinsley', 'gmail_id': 'g7'}
    it, n, _ = _run(COURTNEY, row, 'Practice update', 'See you there.')
    assert n == 0
    assert it['child'] == 'Kinsley'


def test_school_conflict_abstains_when_tagged_kid_has_no_school(v2_on):
    roster = [
        {'name': 'Carter', 'grade': 9, 'school': 'Geffen'},
        {'name': 'Kinsley', 'grade': 9, 'school': ''},
    ]
    row = {'title': 'Geffen Academy: spirit week schedule',
           'child': 'Kinsley', 'gmail_id': 'g8'}
    it, n, _ = _run(roster, row, 'Update', 'Spirit week is coming.')
    assert n == 0
    assert it['child'] == 'Kinsley'


def test_school_conflict_abstains_when_both_schools_named(v2_on):
    row = {'title': 'Geffen Academy and New West Charter joint fair',
           'child': 'Kinsley', 'gmail_id': 'g9'}
    it, n, _ = _run(COURTNEY, row, 'Joint fair', 'Both schools invited.')
    assert n == 0
    assert it['child'] == 'Kinsley'


def test_weekday_sat_is_not_the_test(v2_on):
    row = {'title': 'Bake sale Sat, June 7', 'child': 'Millie',
           'gmail_id': 'g10'}
    it, n, _ = _run(BECKY, row, 'Bake sale', 'See you Saturday.')
    assert n == 0
    assert it['child'] == 'Millie'


def test_allcaps_sat_without_test_context_does_not_fire(v2_on):
    row = {'title': 'SEE YOU SAT MORNING', 'child': 'Millie',
           'gmail_id': 'g11'}
    it, n, _ = _run(BECKY, row, 'REMINDER', 'Doors open at 9.')
    assert n == 0


def test_sat_prep_fits_a_real_high_schooler(v2_on):
    roster = [{'name': 'Kinsley', 'grade': 9, 'school': 'New West Charter'}]
    row = {'title': 'SAT prep session sign-up', 'child': 'Kinsley',
           'gmail_id': 'g12'}
    it, n, _ = _run(roster, row, 'Test prep', 'SAT prep starts soon.')
    assert n == 0
    assert it['child'] == 'Kinsley'


def test_single_age_that_fits_is_untouched(v2_on):
    row = {'title': 'Age 6 birthday party invitation', 'child': 'Caroline',
           'gmail_id': 'g13'}
    it, n, _ = _run(LINDSAY, row, 'Party', 'Turning six!')
    assert n == 0
    assert it['child'] == 'Caroline'


def test_bare_digits_are_not_a_single_age(v2_on):
    # "Gate 6" / "June 6" must not parse as an age.
    assert AR._audience_age_band_v2('Meet at Gate 6 at noon') is None
    assert AR._audience_age_band_v2('Recital June 6') is None


def test_named_in_source_beats_every_v2_reason(v2_on):
    # Gate 0: a kid named in the source email is faithful extraction.
    row = {'title': 'Baby Buds (ages 3-12 months) fall session',
           'child': 'Lily', 'gmail_id': 'g14'}
    it, n, _ = _run(JOSH, row, 'For Lily',
                    'Lily is signed up for Baby Buds sibling helpers.')
    assert n == 0
    assert it['child'] == 'Lily'


def test_user_written_rows_are_never_touched(v2_on):
    row = {'title': 'SAT prep and GHS grant deadline', 'child': 'Millie',
           'gmail_id': 'g15', 'kid_write_source': 'user'}
    it, n, _ = _run(BECKY, row, 'GHS newsletter', 'SAT prep open.')
    assert n == 0
    assert it['child'] == 'Millie'


def test_subset_strip_requires_all_ranks_known(v2_on):
    # An unrankable sibling grade means abstain, not guess.
    roster = [{'name': 'Caroline', 'grade': 0},
              {'name': 'Corbett', 'grade': 'unknownish'}]
    row = {'title': 'River Cats Age 6 swim practice',
           'child': 'Caroline,Corbett', 'gmail_id': 'g16'}
    it, n, _ = _run(roster, row, 'Team', 'Age 6 group.')
    assert n == 0
    assert it['child'] == 'Caroline,Corbett'


def test_months_band_parses_and_years_band_still_works(v2_on):
    assert AR._audience_age_band_v2('ages 3-12 months') == (0, 1)
    assert AR._audience_age_band_v2('6-18 months playgroup') == (0, 2)
    assert AR._audience_age_band_v2('Ages 6-10 soccer') == (6, 10)
    assert AR._audience_age_band_v2('U12 tryouts') == (10, 12)
